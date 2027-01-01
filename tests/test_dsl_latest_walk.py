"""Declared newest-first streams, immutable receipts and safe fallback; offline."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from itertools import count
from pathlib import Path
import string

import pytest
from pydantic import ValidationError

from alertissimo.api import DSLExecutionResult, execute_dsl, validate_dsl
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult, ExecutionPolicy
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.dsl import parse_surface_script
from stored_ir_fixtures import v45_snapshot
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.pipeline import execute_staged_workflow_run
from alertissimo.orchestration.planner import plan_workflow
from alertissimo.orchestration.runtime import WorkflowExecutionError, WorkflowRun
from alertissimo.orchestration.runtime.models import LatestWalkReceipt, LatestWalkCutoff, StepRun, StepRunState, EndpointPlan


def oid(index):
    return "ZTF20" + "a" * 4 + "".join(string.ascii_lowercase[(index // (26 ** n)) % 26] for n in (2, 1, 0))


class Executor:
    def __init__(self, *, size=100, ties=False, broken=False, maximum=3000, page_size=7):
        self.ids = [oid(index) for index in range(size)]
        self.recency = {identity: 60000. + (index // 9 if ties else index) for index, identity in enumerate(self.ids)}
        self.calls, self.sequence = [], count()
        self.broken = broken
        self.policy = ExecutionPolicy(page_size, 100, Path("walk-fixture"), 1000, maximum, maximum)

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = deepcopy(dict(params or {}))
        self.calls.append((broker, origin, endpoint, params))
        if broker == "alerce" and endpoint == "query_objects":
            candidates = [params["oid"]] if "oid" in params else self.ids
            classifier = params.get("classifier", "lc_classifier")
            label = "SN" if classifier == "stamp_classifier" else "SNIa"
            if params.get("class_name", label) != label:
                candidates = []
            if "page" in params:
                candidates = sorted(candidates, key=lambda identity: (-self.recency[identity], identity))
                page, size = params["page"], params["page_size"]
                total = len(candidates)
                candidates = candidates[(page - 1) * size:page * size]
                if self.broken and page == 2:
                    candidates = list(reversed(candidates))
                has_next = page * size < total
            else:
                candidates = sorted(candidates)
                has_next = False
            payload = {"items": [{"oid": identity, "meanra": 10., "meandec": 20., "ndet": 3,
                                  "firstmjd": 59000., "lastmjd": self.recency[identity],
                                  "classifier": classifier, "class": label, "probability": .9}
                                 for identity in candidates], "has_next": has_next}
        elif broker == "alerce" and endpoint == "query_probabilities":
            payload = [{"classifier_name": "lc_classifier", "classifier_version": "fixture", "class_name": "SNIa",
                        "ranking": 1, "probability": .9}]
        elif broker == "alerce" and endpoint == "query_lightcurve":
            identity = params["oid"]
            magnitude = 20. if self.ids.index(identity) % 3 == 0 else 18.
            payload = {"detections": [{"oid": identity, "candid": self.ids.index(identity) * 10 + index,
                                       "mjd": 60000. + index / 10, "fid": 1,
                                       "magpsf": magnitude, "sigmapsf": .1} for index in range(3)],
                       "non_detections": []}
        elif broker == "alerce" and endpoint == "query_forced_photometry":
            payload = []
        elif broker == "lasair" and endpoint == "query":
            ordered = "ORDER BY objects.jdmax DESC, objects.objectId" in params["conditions"]
            candidates = sorted(self.ids, key=lambda identity: (-self.recency[identity], identity)) if ordered else sorted(self.ids)
            if "offset" in params:
                candidates = candidates[params["offset"]:params["offset"] + params["limit"]]
                if ordered and self.broken and params["offset"] == params["limit"]:
                    candidates = list(reversed(candidates))
            payload = [{"objectId": identity, "ramean": 10., "decmean": 20., "ncand": 3,
                        "jdmin": 2459000.5, "jdmax": self.recency[identity] + 2400000.5} for identity in candidates]
        elif broker == "fink" and endpoint == "objects":
            payload = [{"i:objectId": identity, "i:candid": index, "i:jd": 2460000.5,
                        "i:ra": 10., "i:dec": 20., "v:classification": "SN candidate"}
                       for index, identity in enumerate(params["objectId"].split(","))]
        else:
            raise AssertionError((broker, origin, endpoint, params))
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            InternalExecutionId(f"walk:{next(self.sequence)}"), broker, origin, endpoint, params))


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def ids(portfolios):
    return [summary_object_identity(p)[1] for p in portfolios]


COUNT_DSL = ('objects from ztf via alerce\n'
             'fetch classification from lc_classifier\nfetch measurement\n'
             'filter classification@lc_classifier:alerce.best.class = "SNIa" and '
             'count(measurement@ztf:alerce where photometry.g.psf.mag < 19) >= 3\nlatest 20')


def test_alerce_walk_verifies_only_an_ordered_prefix_and_never_refills(graph, monkeypatch):
    executor = Executor(size=200)
    validation = validate_dsl(COUNT_DSL, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    result = execute_dsl(COUNT_DSL, graph=graph, executor=executor, continue_from=None)
    expected = [identity for identity in reversed(executor.ids) if executor.ids.index(identity) % 3][:20]
    assert ids(result.portfolios) == expected
    assert len(executor.calls) < 90
    walk = result.run.steps[0].latest_walk
    assert walk.status == "completed" and walk.cutoff is not None and walk.exhausted_plan_indexes == ()
    assert walk.cutoff.object_id == expected[-1]
    assert walk.cutoff.mjd == executor.recency[expected[-1]]
    assert result.workflow.dsl_version == 50
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run
    snapshot, calls = result.to_dict(), deepcopy(executor.calls)
    def forbidden(*args, **kwargs):
        raise AssertionError("continuation/replay must make no new calls")
    monkeypatch.setattr(executor, "execute", forbidden)
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert ids(replay.steps[-1].portfolios) == expected
    child = execute_dsl("filter summary.detection_count > 100", graph=graph, executor=executor, continue_from=result)
    assert child.portfolios == () and executor.calls == calls and result.to_dict() == snapshot


@pytest.mark.parametrize("broker", ["alerce", "lasair"])
def test_ties_are_stable_across_pages_and_walk_stops_early(graph, broker):
    executor = Executor(size=90, ties=True, page_size=2)
    field = "detection_count" if broker == "alerce" else "time.last_mjd"
    source = f"objects from ztf via {broker}\nwhere summary.{field} >= 0\nlatest 3"
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    expected = sorted(executor.ids, key=lambda identity: (-executor.recency[identity], identity))[:3]
    assert ids(result.portfolios) == expected
    assert len(executor.calls) < 10
    assert result.run.steps[0].latest_walk.cutoff.object_id == expected[-1]
    if broker == "lasair":
        assert all("ORDER BY objects.jdmax DESC, objects.objectId" in call[3]["conditions"] for call in executor.calls)


def test_taxon_label_streams_share_one_global_walk_and_confirmation(graph):
    executor = Executor(size=100, page_size=4)
    source = ('objects from ztf via alerce\nfetch classification where classification.best.taxon = "supernova"\n'
              'confirm by 1 via fink\nlatest 3')
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert ids(result.portfolios) == list(reversed(executor.ids))[:3]
    assert len(result.run.steps[0].endpoint_plans) == 5
    assert len(executor.calls) < 30
    assert {params["class_name"] for broker, _, endpoint, params in executor.calls
            if broker == "alerce" and endpoint == "query_objects" and "class_name" in params} == {
                "SNIa", "SNIbc", "SNII", "SLSN", "SN"}
    assert len([call for call in executor.calls if call[0] == "fink"]) == 3


class MultiBrokerExecutor(Executor):
    """The newest object is returned by discovery but fails the complete class check."""

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = dict(params or {})
        if broker == "lasair" or endpoint == "query_object":
            self.calls.append((broker, origin, endpoint, params))
            # A route may have no covered objects. ALeRCE and Fink know every
            # fixture identity, which is enough to reach the existence quorum.
            payload = [] if broker == "lasair" else {
                "oid": params["oid"], "meanra": 10., "meandec": 20.,
                "lastmjd": self.recency[params["oid"]],
            }
            return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
                InternalExecutionId(f"walk:{next(self.sequence)}"), broker, origin, endpoint, params))

        result = super().execute(broker, origin, endpoint, params, headers)
        newest = self.ids[-1]
        if endpoint == "query_probabilities" and params.get("oid") == newest:
            return replace(result, payload=[{**row, "class_name": "AGN"} for row in result.payload])
        if endpoint == "query_objects" and params.get("oid") == newest and params.get("classifier") == "lc_classifier":
            return replace(result, payload={**result.payload, "items": [
                {**row, "class": "AGN"} for row in result.payload["items"]]})
        if broker == "fink":
            return replace(result, payload=[
                {**row, "v:classification": "AGN"} if row["i:objectId"] == newest else row
                for row in result.payload])
        return result


MULTI = "objects from ztf via alerce, fink, lasair"
CLASS_QUESTION = 'classification.best.taxon = "supernova"'


def test_windowed_headline_condition_has_one_canonical_representation(graph):
    base = "objects from ztf via alerce\nwithin 7d\n"
    programs = (base + f"where {CLASS_QUESTION}", base + f"filter {CLASS_QUESTION}",
                base + 'fetch classification where best.taxon = "supernova"')
    compiled = [validate_dsl(program, graph=graph, continue_from=None) for program in programs]
    assert all(result.is_runnable for result in compiled)
    workloads = [result.compilation.workflow for result in compiled]
    assert workloads[0] == workloads[1] == workloads[2]
    population, classification = workloads[0].steps
    assert population.condition is not None
    assert classification.condition is None and classification.evidence_for == 0
    assert {plan.predicate_realization.params.get("class_name") for plan in compiled[0].plan.steps[0].endpoint_plans
            if plan.predicate_realization is not None} == {"SNIa", "SNIbc", "SNII", "SLSN", "SN"}


@pytest.mark.parametrize("windowed", [True, False])
def test_target_programs_find_locally_verified_supernovae_and_keep_all_voices(graph, windowed):
    executor = MultiBrokerExecutor(size=4)
    clause = f"where {CLASS_QUESTION}"
    selection = f"within 7d\n{clause}" if windowed else f"{clause}\nlatest 100"
    program = f"{MULTI}\n{selection}\nconfirm by 2"
    clock = datetime(1858, 11, 17, tzinfo=timezone.utc) + timedelta(days=60005)
    result = execute_dsl(program, graph=graph, executor=executor, reference_time=clock, continue_from=None)
    assert set(ids(result.portfolios)) == set(executor.ids[:-1])
    assert all(plan.broker != "fink" for plan in result.run.steps[0].endpoint_plans)
    assert {voice.broker for voice in result.workflow.steps[-1].voices} == {"alerce", "fink", "lasair"}
    assert any(e.execution_provenance.broker == "fink" for e in result.staged.execution.steps[-1].executions)
    if windowed:
        # D17: the note gives the reason Fink's class search is not used.
        note = ("fink/ztf: Fink's class index covers past alerts, while Alertissimo reads the class of the latest alert, "
                "so the two can differ; objects found through alerce, lasair")
        assert note in result.to_dict()["run"]["steps"][0]["warnings"]
    else:
        assert result.run.steps[0].latest_walk.status == "completed"
    assert all(plan.predicate_realization is None for plan in result.run.steps[-1].endpoint_plans)
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert set(ids(replay.steps[-1].portfolios)) == set(ids(result.portfolios))


def test_latest_before_class_condition_does_not_refill(graph):
    before = f"{MULTI}\nlatest 1\nfilter {CLASS_QUESTION}"
    after = f"{MULTI}\nwhere {CLASS_QUESTION}\nlatest 1"
    rejected = MultiBrokerExecutor(size=4)
    kept = MultiBrokerExecutor(size=4)
    assert not execute_dsl(before, graph=graph, executor=rejected, continue_from=None).portfolios
    assert ids(execute_dsl(after, graph=graph, executor=kept, continue_from=None).portfolios) == [kept.ids[-2]]


@pytest.mark.parametrize("temporal", [False, True])
def test_out_of_order_fallback_retains_discarded_calls_only_as_audit(graph, monkeypatch, temporal):
    executor = Executor(size=40, broken=True, page_size=7)
    source = COUNT_DSL.replace("latest 20", "latest 10")
    if temporal:
        source = source.replace("fetch classification", 'last within "2023-01-01T00:00:00Z", "2024-01-01T00:00:00Z"\nfetch classification', 1)
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    expected = [identity for identity in reversed(executor.ids) if executor.ids.index(identity) % 3][:10]
    assert ids(result.portfolios) == expected
    walk = result.run.steps[0].latest_walk
    assert walk.status == "fell_back" and walk.cutoff is None and walk.exhausted_plan_indexes == (0,)
    assert len(walk.discarded_execution_ids) >= 2
    assert any(w.startswith("recency_order_violation: alerce/ztf/query_objects") for w in result.run.steps[0].warnings)
    discarded = set()
    for owner, raw, view in zip(result.run.steps, result.staged.execution.steps, result.result.steps):
        if owner.latest_walk:
            discarded.update(owner.latest_walk.discarded_execution_ids)
            assert set(owner.latest_walk.discarded_execution_ids) <= set(owner.execution_ids)
            assert not set(owner.latest_walk.discarded_execution_ids) & {e.execution_id for e in view.executions}
    assert discarded <= {e.internal_execution_id.value for raw in result.staged.execution.steps for e in raw.executions}
    assert not discarded & {e.internal_execution_id.value for p in result.portfolios for e in p.executions}
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run
    calls = deepcopy(executor.calls)
    monkeypatch.setattr(executor, "execute", lambda *a, **k: pytest.fail("replay called provider"))
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert ids(replay.steps[-1].portfolios) == expected
    child = execute_dsl("filter exists summary.identity.object_id", graph=graph, executor=executor, continue_from=result)
    assert ids(child.portfolios) == expected and executor.calls == calls


def test_missing_order_claim_keeps_complete_evaluate_then_rank(graph):
    unclaimed = replace(graph, latest_selection_capabilities=tuple(replace(binding, order=None)
                                                                  for binding in graph.latest_selection_capabilities))
    executor = Executor(size=60)
    executor.policy = replace(executor.policy, evidence_latest_walk_max_calls=1)
    result = execute_dsl(COUNT_DSL.replace("latest 20", "latest 3"), graph=unclaimed, executor=executor, continue_from=None)
    expected = [identity for identity in reversed(executor.ids) if executor.ids.index(identity) % 3][:3]
    assert ids(result.portfolios) == expected
    assert len(executor.calls) == 61 and all(step.latest_walk is None for step in result.run.steps)
    assert {params["oid"] for _, _, endpoint, params in executor.calls if endpoint == "query_lightcurve"} == set(executor.ids)
    assert not any("page" in params for _, _, _, params in executor.calls)


@pytest.mark.parametrize("maximum", [1, 5, 12])
def test_walk_budget_returns_only_verified_candidates(graph, maximum):
    executor = Executor(size=60, maximum=maximum)
    result = execute_dsl(COUNT_DSL, graph=graph, executor=executor, continue_from=None)
    assert len(executor.calls) == maximum
    owner = result.run.steps[0]
    assert owner.latest_walk.status == "budget_exhausted"
    assert any(f"{len(result.portfolios)} passed" in warning for warning in owner.warnings)
    assert len(result.portfolios) < 20
    if maximum == 12:
        assert result.portfolios
    assert all(executor.ids.index(identity) % 3 for identity in ids(result.portfolios))
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert ids(replay.steps[-1].portfolios) == ids(result.portfolios)
    assert WorkflowRun.model_validate_json(result.run.model_dump_json()) == result.run
    child = execute_dsl("filter exists summary.identity.object_id", graph=graph, executor=executor, continue_from=result)
    assert ids(child.portfolios) == ids(result.portfolios)
    assert len(executor.calls) == maximum


def test_receipt_validation_and_version_nine_continuation(graph, monkeypatch):
    valid = StepRun(step_index=0, state=StepRunState.SUCCEEDED,
        endpoint_plans=(EndpointPlan(broker="alerce", origin="ztf", endpoint="query_objects"),),
        execution_ids=("discarded", "fallback"), execution_plan_indexes=(0, 0),
        latest_walk=LatestWalkReceipt(status="fell_back", exhausted_plan_indexes=(0,), discarded_execution_ids=("discarded",)))
    assert StepRun.model_validate_json(valid.model_dump_json()) == valid
    for update, message in (({"status": "bad"}, "Input should be"),
                            ({"discarded_execution_ids": ("foreign",)}, "same step"),
                            ({"exhausted_plan_indexes": (0, 0)}, "distinct"),
                            ({"exhausted_plan_indexes": (1,)}, "unknown exhausted"),
                            ({"discarded_execution_ids": ("discarded", "fallback")}, "fallback results")):
        raw = valid.model_dump()
        raw["latest_walk"].update(update)
        with pytest.raises(ValidationError, match=message):
            StepRun.model_validate(raw)
    raw = valid.model_dump()
    raw["latest_walk"] = {"status": "completed", "exhausted_plan_indexes": ()}
    with pytest.raises(ValidationError, match="null cutoff"):
        StepRun.model_validate(raw)
    executor = Executor(size=30)
    validation = validate_dsl(COUNT_DSL, graph=graph, continue_from=None)
    with pytest.raises(ValidationError, match='spelling contract changed in version 22; recompile from its DSL text'):
        WorkflowIR.model_validate(v45_snapshot(validation.compilation.workflow, 9))
    # Keep the version-9 replay contract under test with an equivalent explicit
    # g-domain quantifier: its placeholder path was never case-folded.
    legacy_source = COUNT_DSL.replace(
        'count(measurement@ztf:alerce where photometry.g.psf.mag < 19) >= 3',
        'for any {band} in [g]: (count(measurement@ztf:alerce where photometry.{band}.psf.mag < 19) >= 3)')
    validation = validate_dsl(legacy_source, graph=graph, continue_from=None)
    saved = v45_snapshot(validation.compilation.workflow, 9)
    emitted = saved["steps"][-1]["predicate"]
    binder = next(term for term in emitted.get("operands", [emitted]) if term["kind"] == "quantifier")
    binder["parameter"] = "filter"
    aggregate = binder["operand"]["left"]
    del aggregate["combine"]
    aggregate["condition"]["left"]["field_path"] = "photometry.{filter}.psf.mag"
    legacy = WorkflowIR.model_validate(saved)
    staged = execute_staged_workflow_run(plan_workflow(legacy, graph), EndpointRegistry(), executor, graph=graph, _disable_walk=True)
    parent = DSLExecutionResult(source=legacy_source, surface=parse_surface_script(legacy_source),
        compilation=validation.compilation.model_copy(update={"workflow": legacy}), staged=staged, result=staged.normalized)
    assert "latest_walk" not in parent.run.model_dump_json()
    assert WorkflowRun.model_validate_json(parent.run.model_dump_json()) == parent.run
    calls = deepcopy(executor.calls)
    child = execute_dsl("filter exists summary.identity.object_id", graph=graph, executor=executor, continue_from=parent)
    assert child.workflow.dsl_version == 50 and executor.calls == calls
    current = execute_dsl(COUNT_DSL, graph=graph, executor=Executor(size=30), continue_from=None)
    from alertissimo.orchestration.ir import models
    monkeypatch.setattr(models, "CURRENT_DSL_VERSION", 9)
    with pytest.raises(ValidationError, match="newer than supported version 9"):
        WorkflowRun.model_validate_json(current.run.model_dump_json())


@pytest.mark.parametrize("exhausted,expected_calls", [(False, 1), (True, 0)])
def test_walked_misses_only_settle_absence_after_exhaustion(graph, exhausted, expected_calls):
    from alertissimo.orchestration.ir import (
        ConfirmStep,
        PruneStep,
        RetrieveClassificationStep,
        Source,
        ComparisonPredicate,
        SemanticReference,
        PredicateLiteral,
    )
    from alertissimo.orchestration.ir import RecencyStep, RetrievePopulationStep
    from alertissimo.orchestration.runtime.models import (
        PredicateRealization, EndpointPlanRef, CandidateInputRef, MaterialInputRef,
    )
    from alertissimo.orchestration.runtime import StepExecutionResult, WorkflowExecutionResult
    from alertissimo.orchestration.binding.models import StepBindingResult
    from alertissimo.orchestration.normalization import normalize_execution, ExecutionPortfolioResult, StepPortfolioResult
    from alertissimo.orchestration.pipeline import StagedWorkflowResult
    from alertissimo.orchestration.normalization.models import WorkflowPortfolioResult
    from alertissimo.data_layer.runtime.classification_headline import resolve_taxon
    identity = oid(5)
    question = ComparisonPredicate(operator="=", left=SemanticReference(
        semantic_type="classification", field_path="best.taxon"), right=PredicateLiteral(value=resolve_taxon("supernova")))
    sources = [Source(broker=broker, origin="ztf") for broker in ("alerce", "fink")]
    workflow = WorkflowIR(steps=[
        RetrievePopulationStep(sources=sources),
        RetrieveClassificationStep(sources=[sources[1]], evidence_for=2), PruneStep(where=question),
        ConfirmStep(voices=[sources[1]], where=question, required_agreement=1),
        RecencyStep(count=1),
    ])
    roots = tuple(EndpointPlan(broker=broker, origin="ztf", endpoint=endpoint,
                              predicate_realization=PredicateRealization(pushdown=question))
                  for broker, endpoint in (("alerce", "query_objects"), ("fink", "conesearch")))
    reference = (EndpointPlanRef(step_index=0, plan_index=1),)
    consumer = EndpointPlan(broker="fink", origin="ztf", endpoint="objects", semantic_type="classification",
                            candidate_input_from=CandidateInputRef(step_index=0), discovery_evidence_from=reference)
    parent = StepRun(step_index=0, state=StepRunState.SUCCEEDED, endpoint_plans=roots,
        execution_ids=("ordered-objects", "empty-pair"), execution_plan_indexes=(0, 1),
        latest_walk=LatestWalkReceipt(status="completed", exhausted_plan_indexes=(0, 1) if exhausted else (0,),
                                     cutoff=LatestWalkCutoff(mjd=60005., origin="ztf", object_id=identity)))
    steps = (parent,
             StepRun(step_index=1, endpoint_plans=(consumer,), material_input_from=MaterialInputRef(step_index=0)),
             StepRun(step_index=2, candidate_input_from=CandidateInputRef(step_index=1)),
             StepRun(step_index=3, endpoint_plans=(consumer.model_copy(update={"candidate_input_from": CandidateInputRef(step_index=2)}),),
                     material_input_from=MaterialInputRef(step_index=2)),
             StepRun(step_index=4, material_input_from=MaterialInputRef(step_index=3)))
    raw = (ExecutionResult({"items": [{"oid": identity, "meanra": 10., "meandec": 20., "ndet": 3,
                                      "lastmjd": 60005., "class": "SNIa", "classifier": "lc_classifier"}]},
                           InternalExecutionProvenance(InternalExecutionId("ordered-objects"), "alerce", "ztf", "query_objects", {})),
           ExecutionResult([], InternalExecutionProvenance(InternalExecutionId("empty-pair"), "fink", "ztf", "conesearch", {})))
    view = StepPortfolioResult(step_index=0, executions=tuple(ExecutionPortfolioResult(
        execution_id=execution.internal_execution_id.value, portfolios=normalize_execution(execution)) for execution in raw))
    root_workflow = workflow.model_copy(update={"steps": workflow.steps[:1]})
    root_run = WorkflowRun.model_construct(workflow=root_workflow, steps=(parent,))
    prefix = StagedWorkflowResult(execution=WorkflowExecutionResult(run=root_run, steps=(StepExecutionResult(0, raw),)),
                                 bindings=(StepBindingResult(0, ()),), normalized=WorkflowPortfolioResult(root_run, (view,)))
    planned = WorkflowRun(workflow=workflow, steps=tuple(step.model_copy(update={"state": StepRunState.PLANNED, "latest_walk": None}) for step in steps))
    executor = Executor(size=10)
    result = execute_staged_workflow_run(planned, EndpointRegistry(), executor, graph=graph,
        _disable_walk=True, _preserved_execution=prefix, _prior_steps=(view,))
    assert len(executor.calls) == expected_calls
    assert ids(result.normalized.steps[-1].portfolios) == ([identity] if not exhausted else [])
    replay = normalize_workflow_execution(result.execution, graph=graph)
    assert ids(replay.steps[-1].portfolios) == ids(result.normalized.steps[-1].portfolios)


def test_sql_order_violation_uses_the_existing_identity_scan_for_fallback(graph):
    executor = Executor(size=30, broken=True, page_size=2)
    source = "objects from ztf via lasair\nwhere summary.time.last_mjd >= 0\nlatest 5"
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert ids(result.portfolios) == list(reversed(executor.ids))[:5]
    receipt = result.run.steps[0].latest_walk
    assert receipt.status == "fell_back" and receipt.discarded_execution_ids
    assert executor.calls[-1][3]["conditions"].endswith("ORDER BY objects.objectId")
    assert any(w.startswith("recency_order_violation: lasair/ztf/query") for w in result.run.steps[0].warnings)
    replay = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert ids(replay.steps[-1].portfolios) == ids(result.portfolios)
