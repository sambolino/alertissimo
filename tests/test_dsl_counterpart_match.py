"""Counterpart acquisition owns receipts; geometric association keeps identities separate."""
from copy import deepcopy
from dataclasses import replace
from itertools import count

import pytest
from pydantic import ValidationError

from alertissimo.api import DSLExecutionResult, execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.execution.executor import EndpointPaginationError
from alertissimo.data_layer.execution.policy import load_execution_policy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.local_semantics import finalize_local_semantics
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.pipeline import execute_staged_workflow_run
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.runtime import WorkflowExecutionError, WorkflowRun

IDS = ("123456789123456789", "123456789123456790")
OUTSIDE = "923456789123456789"
LASAIR_IDS = ("ZTF20aaaaaaa", "ZTF20ccccccc")


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def program(origin="ztf", broker="alerce", *, ids=IDS):
    other = "lsst" if origin == "ztf" else "ztf"
    return (f'objects {", ".join(ids)} from {origin} via alerce\n'
            f'match from {other} via {broker} on position inside 1arcsec\n')


def identities(portfolios):
    return {summary_object_identity(item) for item in portfolios}


class Executor:
    def __init__(self, origin="ztf", *, mode="normal", policy=None):
        self.origin, self.mode, self.calls = origin, mode, []
        self.serial = count()
        self.policy = policy or load_execution_policy()

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = deepcopy(dict(params or {}))
        self.calls.append((broker, origin, endpoint, params))
        if origin == self.origin:
            assert (broker, endpoint) == ("alerce", "query_object")
            oid = str(params["oid"])
            index = IDS.index(oid)
            ra = 120. if self.mode == "same-position" else 120. + index
            payload = {"oid": oid, "meanra": ra, "meandec": -6., "ndet": 3, "n_det": 3,
                       "firstmjd": 59000., "lastmjd": 59002.}
            if self.mode == "missing-position" and index:
                payload.pop("meanra")
        else:
            if self.mode == "page-cap":
                raise EndpointPaginationError("counterpart page cap; narrow your search")
            if self.mode == "outage" or self.mode == "partial-outage" and params.get("ra") == 121.:
                raise RuntimeError("synthetic unavailable cone")
            # Include an out-of-cone result: normalization keeps it, the local
            # geometric test rejects it. Its ID never becomes a new candidate.
            rows = ([(IDS[0], 120.00005), (OUTSIDE, 140.)]
                    if params.get("ra", 120.) == 120. and self.mode != "empty" else [])
            if broker == "alerce":
                assert endpoint == "query_objects"
                values = [{"oid": oid, "meanra": ra, "meandec": -6., "ndet": 4, "n_det": 4,
                           "firstmjd": 59001., "lastmjd": 59002.} for oid, ra in rows]
                payload = {"items": values, "has_next": False} if origin == "ztf" else values
            elif broker == "fink" and endpoint == "objects":
                assert origin == "lsst"
                payload = [{"r:diaObjectId": oid, "r:ra": 120.00005 if oid == IDS[0] else 140.,
                            "r:dec": -6., "r:nDiaSources": 4}
                           for oid in params["diaObjectId"].split(",")]
            elif broker == "fink":
                assert endpoint == "conesearch"
                payload = ([{"i:objectId": oid, "i:candid": 100 + i, "i:ra": ra, "i:dec": -6.,
                             "i:jd": 2459002.5, "i:ndethist": 4, "i:fid": 1, "i:magpsf": 19.}
                            for i, (oid, ra) in enumerate(rows)] if origin == "ztf" else
                           [{"r:diaObjectId": oid, "r:ra": ra, "r:dec": -6., "r:nDiaSources": 4,
                             "r:midpointMjdTai": 59002.} for oid, ra in rows])
            else:
                assert (broker, origin) == ("lasair", "ztf")
                if endpoint == "cone":
                    payload = [{"object": LASAIR_IDS[0] if oid == IDS[0] else LASAIR_IDS[1]} for oid, _ in rows]
                else:
                    assert endpoint == "query"
                    payload = [{"objectId": LASAIR_IDS[0], "ramean": 120.00005, "decmean": -6., "ncand": 4,
                                "jdmin": 2459001.5, "jdmax": 2459002.5},
                               {"objectId": LASAIR_IDS[1], "ramean": 140., "decmean": -6., "ncand": 4,
                                "jdmin": 2459001.5, "jdmax": 2459002.5}]
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"counterpart:{next(self.serial)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


@pytest.mark.parametrize("origin,broker", [("ztf", "alerce"), ("lsst", "alerce"), ("ztf", "fink")])
def test_counterparts_acquired_per_candidate_with_symmetric_edges_and_no_identity_fusion(graph, origin, broker):
    source = program(origin, broker)
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    executor = Executor(origin)
    assert executor.calls == []
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    other = "lsst" if origin == "ztf" else "ztf"
    assert [step.op for step in result.workflow.steps] == ["population", "population", "match"]
    assert result.workflow.steps[1].where is None
    assert result.workflow.dsl_version == 47
    assert identities(result.portfolios) == {(origin, IDS[0]), (other, IDS[0])}
    cones = [call for call in executor.calls if call[1] == other and call[2] != "objects"]
    assert len(cones) == 2 and [call[3]["ra"] for call in cones] == [120., 121.]
    assert all(call[3]["dec"] == -6. and call[3]["radius"] == 1. for call in cones)
    assert result.run.steps[2].execution_plan_indexes == ((0, 0, 1) if broker == "fink" else (0, 0))
    assert len(result.result.steps[2].executions) == (3 if broker == "fink" else 2)
    assert OUTSIDE in {summary_object_identity(p)[1] for e in result.result.steps[2].executions for p in e.portfolios}
    assert identities(result.result.steps[0].portfolios) == {(origin, oid) for oid in IDS}
    assert all(not p.edges for p in result.result.steps[0].portfolios)
    left, right = result.portfolios
    edge, = left.edges
    reverse, = right.edges
    assert edge.internal_edge_id == reverse.internal_edge_id
    assert edge.subject == reverse.target and edge.target == reverse.subject
    assert edge.edge_type == "--spatially_near--" and 0 < edge.fields["angular_separation"] < 1
    assert result.found_by(next(p for p in result.portfolios if summary_object_identity(p)[0] == origin)) == ("alerce",)
    assert result.found_by(next(p for p in result.portfolios if summary_object_identity(p)[0] == other)) == ()
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run


@pytest.mark.parametrize("mode,expected_count", [("normal", 2), ("empty", 0), ("partial-outage", 2), ("missing-position", 2), ("same-position", 3)])
def test_replay_and_continuation_make_no_new_calls_and_keep_completed_views(graph, monkeypatch, mode, expected_count):
    executor = Executor(mode=mode)
    source = program() + 'filter exists summary.identity.object_id\n'
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert len(result.portfolios) == expected_count
    if mode in {"partial-outage", "missing-position"}:
        assert any(warning.startswith("evidence_unavailable:") for warning in result.run.steps[2].warnings)
    before, calls = result.to_dict(), deepcopy(executor.calls)
    if mode == "same-position":
        assert len([c for c in calls if c[1] == "lsst"]) == 1
    def forbidden(*args, **kwargs):
        raise AssertionError("provider must not be called during replay or continuation")
    monkeypatch.setattr(executor, "execute", forbidden)
    replay = finalize_local_semantics(normalize_workflow_execution(result.staged.execution, graph=graph))
    assert identities(replay.steps[-1].portfolios) == identities(result.portfolios)
    child = execute_dsl('filter exists summary.identity.object_id', graph=graph, executor=executor, continue_from=result)
    assert identities(child.portfolios) == identities(result.portfolios)
    assert executor.calls == calls and result.to_dict() == before
    assert child.workflow.steps[:len(result.workflow.steps)] == result.workflow.steps


def test_composite_counterpart_cone_uses_declared_supplement_and_keeps_both_receipts(graph):
    executor = Executor("lsst")
    result = execute_dsl(program("lsst", "lasair"), graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {("lsst", IDS[0]), ("ztf", LASAIR_IDS[0])}
    assert [call[2] for call in executor.calls] == ["query_object", "query_object", "cone", "cone", "query"]
    assert result.run.steps[2].execution_plan_indexes == (0, 0, 1)
    assert LASAIR_IDS[0] in executor.calls[-1][3]["conditions"]
    assert LASAIR_IDS[1] in executor.calls[-1][3]["conditions"]


@pytest.mark.parametrize("mode,reason", [("page-cap", "narrow your search"), ("outage", "every candidate")])
def test_operational_limits_and_systemic_outages_fail_instead_of_becoming_absence(graph, mode, reason):
    with pytest.raises(WorkflowExecutionError, match=reason):
        execute_dsl(program(), graph=graph, executor=Executor(mode=mode), continue_from=None)


def test_counterpart_calls_share_the_global_evidence_budget(graph):
    policy = replace(load_execution_policy(), evidence_soft_calls=1, evidence_max_calls=1)
    executor = Executor(policy=policy)
    with pytest.raises(WorkflowExecutionError, match="evidence_max_calls=1.*narrow your search"):
        execute_dsl(program(), graph=graph, executor=executor, continue_from=None)
    assert len([call for call in executor.calls if call[1] == "lsst"]) == 1


@pytest.mark.parametrize("origin", ["ztf", "lsst"])
@pytest.mark.parametrize("broker", ["alerce", "fink", "lasair", "antares"])
def test_counterpart_pairs_plan_without_provider_calls_or_name_the_position_gap(graph, origin, broker):
    validation = validate_dsl(program(origin, broker), graph=graph, continue_from=None)
    if origin == "lsst" and broker == "fink":
        assert not validation.is_runnable
        assert "fink/ztf" in str(validation.lowering_error)
        assert "measurement positions cannot substitute" in str(validation.lowering_error)
        return
    assert validation.is_runnable, validation.lowering_error
    assert validation.plan.steps[2].candidate_input_from.step_index == 0
    root = validation.plan.steps[2].endpoint_plans[0]
    assert root.broker == broker and root.origin != origin
    assert root.candidate_input_from.step_index == 0
    if broker == "fink":
        assert any(plan.endpoint == "objects" and plan.required
                   for plan in validation.plan.steps[2].endpoint_plans)
    estimate = validation.plan.expected_calls[f"{root.origin}/{broker}"]["evidence_calls_worst_case"]
    assert estimate == (None if broker in {"fink", "lasair"} else 2)


@pytest.mark.parametrize("clause,reason", [
    ("match from lsst via fink within 3d on position inside 1arcsec", "time anchors"),
    ("match from icecube via fink on position inside 1arcsec", "counterpart"),
    ("ranked by chance coincidence", "not part of the beta DSL"),
])
def test_unimplemented_science_remains_not_runnable_before_calls(graph, clause, reason):
    source = program().split('match from')[0] + clause
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert not validation.is_runnable
    assert reason in str(validation.lowering_error)


def test_version_11_local_run_still_loads_and_continues_while_version_12_refuses_11_runtime(graph, monkeypatch):
    from alertissimo.orchestration.ir import models
    source = program().split('match from')[0]
    validation = validate_dsl(source, graph=graph, continue_from=None)
    legacy = WorkflowIR.model_validate({"dsl_version": 11, "steps": [{
        "op": "lookup", "sources": [{"broker": "alerce", "origin": "ztf"}],
        "target": {"kind": "object", "ids": list(IDS)},
    }]})
    run = plan_workflow(legacy, graph)
    executor = Executor()
    staged = execute_staged_workflow_run(run, EndpointRegistry(), executor, graph=graph)
    finalized = finalize_local_semantics(staged.normalized)
    previous = DSLExecutionResult(source=source, surface=validation.surface,
        compilation=validation.compilation.model_copy(update={"workflow": legacy}),
        staged=staged, result=finalized)
    calls = deepcopy(executor.calls)
    child = execute_dsl('filter exists summary.identity.object_id', graph=graph, executor=executor, continue_from=previous)
    assert child.workflow.dsl_version == 47 and executor.calls == calls
    current = execute_dsl(program(), graph=graph, executor=Executor(), continue_from=None)
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 11)
    with pytest.raises(ValidationError, match="newer than supported version 11"):
        WorkflowRun.model_validate_json(current.run.model_dump_json())


def test_empty_current_population_makes_counterpart_plans_vacuous(graph):
    source = program("lsst", "lasair").replace("match from", "filter summary.detection_count > 999\nmatch from")
    executor = Executor("lsst")
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert result.portfolios == ()
    assert len(executor.calls) == 2  # Lookups only, no cones or supplements.
    assert result.run.steps[-1].vacuous_plan_indexes == (0, 1)
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run


def test_later_filter_uses_the_matched_material_without_refilling_or_repeating_cones(graph):
    source = program() + "filter summary@ztf:alerce.detection_count > 2\n"
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == {("ztf", IDS[0])}
    assert identities(result.result.steps[2].portfolios) == {("ztf", IDS[0]), ("lsst", IDS[0])}
    assert len(executor.calls) == 4
    replay = finalize_local_semantics(normalize_workflow_execution(result.staged.execution, graph=graph))
    assert identities(replay.steps[-1].portfolios) == identities(result.portfolios)


def test_new_match_does_not_treat_an_inherited_counterpart_as_fresh_membership(graph):
    class Recheck(Executor):
        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if origin == "lsst" and len(self.calls) >= 4:
                self.mode = "empty"
            return super().execute(broker, origin, endpoint, params=params, headers=headers)
    source = program() + "match from lsst via alerce on position inside 1arcsec\n"
    result = execute_dsl(source, graph=graph, executor=Recheck(), continue_from=None)
    assert len(result.result.steps[2].portfolios) == 2
    assert result.portfolios == ()
    replay = finalize_local_semantics(normalize_workflow_execution(result.staged.execution, graph=graph))
    assert replay.steps[-1].portfolios == ()
