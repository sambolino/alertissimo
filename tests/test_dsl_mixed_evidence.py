"""Whole initial Boolean conditions over required summary/classification material."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from itertools import count

import pytest
from alertissimo.orchestration.ir.predicates import canonical_predicate

from alertissimo.api import execute_dsl, validate_dsl
from alertissimo.data_layer.execution import ExecutionResult
from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance
from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
from alertissimo.data_layer.runtime.recipes import ConstantValueSource
from alertissimo.dsl import SurfaceLoweringError
from alertissimo.dsl.predicate_lowering import lower_expression_predicate
from alertissimo.orchestration.ir import WorkflowIR
from alertissimo.orchestration.normalization import normalize_workflow_execution, summary_object_identity
from alertissimo.orchestration.planner import PlanningDeferredError
from alertissimo.orchestration.runtime import WorkflowExecutionError
from alertissimo.orchestration.validation import initial_material_gaps


IDS = tuple(f"ZTF20{letter * 7}" for letter in "abcd")
SUMMARY = "summary@ztf:alerce.detection_count"
IA_PROB = "classification@snn:fink.contest.SNIa.nonIa.probability"
PROB = "classification@snn:fink.contest.supernova.all.probability"
COUNTS = (10, 10, 1, None)
CONE = "objects from ztf via alerce\ninside (124.88, -6.02, 5arcsec)\n"


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def identities(portfolios):
    return [summary_object_identity(portfolio)[1] for portfolio in portfolios]


def program(condition, *, latest=None, requirement_first=True, inline=False, broker="alerce", time=""):
    selection = "" if latest is None else f"latest {latest}\n"
    requirement = "fetch classification via fink\n"
    if inline:
        clauses = f"fetch classification via fink where {condition}\n"
    else:
        clause = "where" if requirement_first else "filter"
        clauses = requirement + f"{clause} {condition}\n"
    return CONE.replace("via alerce", f"via {broker}") + time + clauses + selection


class Executor:
    def __init__(self, *, fail_fink=False):
        self.calls, self.ids = [], count()
        self.fail_fink = fail_fink

    def execute(self, broker, origin, endpoint, params=None, headers=None):
        params = deepcopy(dict(params or {}))
        self.calls.append((broker, endpoint, params))
        assert origin == "ztf"
        if (broker, endpoint) == ("alerce", "query_objects"):
            # No native partial predicate may prune either side of the OR.
            assert not {"ndet", "n_det", "class_name", "classifier", "probability"} & params.keys()
            payload = {"items": [
                {"oid": oid, "meanra": 124.88, "meandec": -6.02,
                 "firstmjd": 58000, "lastmjd": 61005 - index, "ndet": COUNTS[index]}
                for index, oid in enumerate(IDS)
            ]}
        elif (broker, endpoint) == ("lasair", "cone"):
            payload = [{"object": oid, "separation": 1.0} for oid in IDS]
        elif (broker, endpoint) == ("lasair", "query"):
            payload = [{"objectId": oid, "ramean": 124.88, "decmean": -6.02,
                        "ncand": COUNTS[index], "jdmin": 2458000.5, "jdmax": 2461005.5 - index}
                       for index, oid in enumerate(IDS)]
        else:
            assert (broker, endpoint) == ("fink", "objects")
            if self.fail_fink:
                raise RuntimeError("controlled explicit classification outage")
            payload = []
            for oid in params["objectId"].split(","):
                for point in range(2):
                    label = "SN candidate" if oid == IDS[1] or oid == IDS[0] and point == 0 else "AGN"
                    probability = 0.2 if oid == IDS[0] and point == 0 else 0.99
                    assertion = {} if oid == IDS[3] else {"v:classification": label, "d:snn_sn_vs_all": probability, "d:snn_snia_vs_nonia": 0.95 if label=="SN candidate" else 0.1}
                    quality = {} if oid == IDS[3] else {"i:drb": 0.95 if oid in (IDS[1], IDS[2]) else 0.2}
                    payload.append({"i:objectId": oid, "i:candid": 1000 + IDS.index(oid) * 10 + point,
                                    "i:jd": 2462000.5 + point, "i:fid": 1, "i:magpsf": 19.0,
                                    "i:sigmapsf": 0.1, "i:ra": 124.88, "i:dec": -6.02,
                                    "i:ndethist": 50, "i:jdendhist": 2465000.5, **assertion, **quality})
        return ExecutionResult(payload=payload, execution_provenance=InternalExecutionProvenance(
            internal_execution_id=InternalExecutionId(f"mixed:{next(self.ids)}"),
            broker=broker, origin=origin, endpoint=endpoint, params=params,
        ))


@pytest.mark.parametrize("condition,expected", [
    (f'{SUMMARY} >= 5 and ({IA_PROB} >= 0.8 and {PROB} >= 0.8)', [IDS[1]]),
    (f'{SUMMARY} <= 2 or ({IA_PROB} >= 0.8 and {PROB} >= 0.8)', [IDS[1], IDS[2]]),
    (f'not ({SUMMARY} >= 5 or {IA_PROB} >= 0.8)', [IDS[2]]),
    (f'({SUMMARY} >= 5 and {IA_PROB} >= 0.8) and {PROB} >= 0.8', [IDS[1]]),
])
@pytest.mark.parametrize("requirement_first", [False, True])
def test_full_mixed_expression_is_preserved_and_evaluated_after_retrieval(graph, condition, expected, requirement_first):
    source = program(condition, requirement_first=requirement_first)
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["population", "get_classification"]
    assert result.workflow.steps[0].condition is None
    assert result.workflow.steps[1].condition == canonical_predicate(
        lower_expression_predicate(condition, frozenset({"summary", "classification"})))
    assert identities(result.result.steps[0].portfolios) == list(IDS)
    assert identities(result.result.steps[1].portfolios) == expected
    assert identities(result.portfolios) == expected
    assert [name for _, name, _ in executor.calls] == ["query_objects", "objects"]
    assert executor.calls[-1][2] == {"objectId": ",".join(IDS)}
    assert sum(r.semantic_type == "measurement@ztf:fink" for p in result.portfolios for r in p.records) == 2 * len(expected)
    assert identities(normalize_workflow_execution(result.staged.execution).steps[-1].portfolios) == expected
    assert WorkflowIR.model_validate_json(result.workflow.model_dump_json()) == result.workflow


def test_inline_mixed_predicate_keeps_summary_qualification_and_assertion_correlation(graph):
    condition = f'{SUMMARY} >= 5 and classification@snn:fink.contest.SNIa.nonIa.probability >= 0.8 and classification@snn:fink.contest.supernova.all.probability >= 0.8'
    result = execute_dsl(program(condition, inline=True), graph=graph, executor=Executor(), continue_from=None)
    # A has high-Ia/low-SN and low-Ia/high-SN rows of the same SNN producer; no row satisfies both.
    assert identities(result.portfolios) == [IDS[1]]


def test_named_classifier_does_not_treat_summary_origin_as_another_model(graph):
    condition = f'{SUMMARY} >= 5 and {IA_PROB} >= 0.8 and {PROB} >= 0.8'
    source = program(condition).replace("classification via fink", "classification from snn via fink")
    result = execute_dsl(source, graph=graph, executor=Executor(), continue_from=None)
    assert identities(result.portfolios) == [IDS[1]]


def test_initial_condition_matches_explicit_retrieval_and_continuation_filter(graph):
    condition = f'{SUMMARY} <= 2 or ({IA_PROB} >= 0.8 and {PROB} >= 0.8)'
    fresh = execute_dsl(program(condition), graph=graph, executor=Executor(), continue_from=None)
    executor = Executor()
    base = execute_dsl(CONE, graph=graph, executor=executor, continue_from=None)
    snapshot = base.to_dict()
    continued = execute_dsl(f"fetch classification via fink\nfilter {condition}\n",
                            graph=graph, executor=executor, continue_from=base)
    assert identities(fresh.portfolios) == identities(continued.portfolios) == [IDS[1], IDS[2]]
    assert [name for _, name, _ in executor.calls] == ["query_objects", "objects"]
    assert base.to_dict() == snapshot


@pytest.mark.parametrize("summary,expected", [
    ("summary.detection_count", [IDS[1]]), (SUMMARY, []),
])
def test_unqualified_summary_keeps_existing_any_matching_record_semantics(graph, summary, expected):
    source = program(f'{summary} >= 20 and {IA_PROB} >= 0.8 and {PROB} >= 0.8')
    result = execute_dsl(source, graph=graph, executor=Executor(), continue_from=None)
    # Fink reports 50; ALeRCE reports <=10. Qualification determines the assertion.
    assert identities(result.portfolios) == expected


def test_whole_or_runs_before_latest_and_continuation_never_refills_it(graph):
    condition = f'{SUMMARY} <= 2 or ({IA_PROB} >= 0.8 and {PROB} >= 0.8)'
    executor = Executor()
    first = execute_dsl(program(condition, latest=1), graph=graph, executor=executor, continue_from=None)
    assert identities(first.portfolios) == [IDS[1]]
    assert first.workflow.steps[-1].op == "latest"
    snapshot = first.to_dict()
    second = execute_dsl("fetch lightcurve via fink\n", graph=graph, executor=executor, continue_from=first)
    assert executor.calls[-1][2] == {"objectId": IDS[1]}
    previous_calls = deepcopy(executor.calls)
    third = execute_dsl(f"filter {SUMMARY} <= 2\nfetch lightcurve via fink\n",
                        graph=graph, executor=executor, continue_from=second)
    assert third.portfolios == ()  # C was initially eligible; do not refill B.
    assert executor.calls == previous_calls
    assert first.to_dict() == snapshot
    assert second.workflow.steps[:len(first.workflow.steps)] == first.workflow.steps
    assert third.workflow.steps[:len(second.workflow.steps)] == second.workflow.steps


def test_mixed_condition_composes_with_existing_time_and_latest_boundaries(graph):
    condition = f'{SUMMARY} <= 2 or ({IA_PROB} >= 0.8 and {PROB} >= 0.8)'
    source = program(condition, latest=2, time="first within 10d\n")
    reference = datetime(1858, 11, 17, tzinfo=timezone.utc) + timedelta(days=58005)
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None, reference_time=reference)
    assert identities(result.portfolios) == [IDS[1], IDS[2]]
    assert result.run.steps[0].time_reference == reference
    assert result.workflow.steps[-1].op == "latest"
    assert executor.calls[0][2]["firstmjd"] == [57995.0, 58005.0]


def test_composite_discovery_can_supply_required_summary_fields(graph):
    condition = f'summary@ztf:lasair.time.last_mjd >= 59000 and {IA_PROB} >= 0.8 and {PROB} >= 0.8'
    executor = Executor()
    result = execute_dsl(program(condition, latest=1, broker="lasair"), graph=graph, executor=executor, continue_from=None)
    assert identities(result.portfolios) == [IDS[1]]
    assert result.run.steps[0].endpoint_plans[1].required
    assert [name for _, name, _ in executor.calls] == ["cone", "query", "objects"]
    owner = (result.workflow.steps[0],)
    predicate = result.workflow.steps[-2].condition
    summary = "summary@ztf:lasair.time.last_mjd"
    assert summary in initial_material_gaps(predicate, owner, graph, discovery_only=True)
    assert summary not in initial_material_gaps(predicate, owner, graph)
    replayed = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert identities(replayed.steps[-1].portfolios) == [IDS[1]]


@pytest.mark.parametrize("change", ["optional", "projection"])
def test_optional_or_unprojected_summary_cannot_establish_mixed_admission(graph, change):
    altered = graph
    if change == "projection":
        recipes = []
        for recipe in graph.recipe_capabilities:
            if (recipe.broker, recipe.origin, recipe.op) == ("lasair", "ztf", "cone_search"):
                calls = []
                for call in recipe.calls:
                    params = tuple(replace(param, source=ConstantValueSource(param.source.value.replace(",objects.jdmax", "")))
                                   if call.endpoint == "query" and param.parameter == "selected" else param
                                   for param in call.params)
                    calls.append(replace(call, params=params))
                recipe = replace(recipe, calls=tuple(calls))
            recipes.append(recipe)
        altered = replace(graph, recipe_capabilities=tuple(recipes))
    condition = f'summary@ztf:lasair.time.last_mjd >= 59000 and {IA_PROB} >= 0.8'
    source = program(condition, broker="lasair", latest=1 if change == "projection" else None)
    validation = validate_dsl(source, graph=altered, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    completion, = (step for step in validation.compilation.workflow.steps if step.op == "get_summary")
    assert [component.field_path for component in completion.required_components] == ["time.last_mjd"]


def test_legacy_classifier_producer_does_not_borrow_another_calls_broker(graph):
    field = next(field for field in graph.fields_for_endpoint("fink", "ztf", "objects")
                 if field.semantic_record_type == "classification@fink" and field.relative_field_path == "best.class")
    borrowed = replace(field, broker="alerce", endpoint="query_objects", semantic_record_type="classification@fink",
                       semantic_path="classification@fink.best.probability", relative_field_path="best.probability")
    recipes = tuple(replace(recipe, calls=(replace(recipe.calls[0], outputs=recipe.calls[0].outputs + (borrowed,)),)
                           + recipe.calls[1:])
                    if (recipe.broker, recipe.origin, recipe.op) == ("alerce", "ztf", "cone_search") else recipe
                    for recipe in graph.recipe_capabilities)
    altered = replace(graph, recipe_capabilities=recipes)
    source = program(f"{SUMMARY} >= 5 and classification@fink:fink.best.probability >= 0.8")
    executor = Executor()
    with pytest.raises(SurfaceLoweringError, match=r"best\.probability.*ontology_undeliverable_condition_path"):
        execute_dsl(source, graph=altered, executor=executor, continue_from=None)
    assert executor.calls == []


def test_unqualified_classification_channels_stay_deferred(graph):
    condition = f'{IA_PROB} >= 0.8 and classification@lc_classifier.best.class = "SN"'
    source = program(condition)
    assert not validate_dsl(source, graph=graph, continue_from=None).is_runnable
    executor = Executor()
    with pytest.raises((SurfaceLoweringError, PlanningDeferredError)):
        execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert executor.calls == []


def test_explicit_classification_and_measurement_supply_mixed_evidence_before_latest(graph):
    condition = f'{IA_PROB} >= 0.8 and measurement@ztf:fink.quality.real_bogus >= 0.9'
    source = program(condition, latest=1, requirement_first=False).replace(
        "filter ", "fetch measurement via fink\nfilter ", 1,
    )
    validation = validate_dsl(source, graph=graph, continue_from=None)
    assert validation.is_runnable, validation.lowering_error
    executor = Executor()
    result = execute_dsl(source, graph=graph, executor=executor, continue_from=None)
    assert [step.op for step in result.workflow.steps] == ["population", "get_classification", "get_measurement", "latest"]
    assert result.workflow.steps[1].evidence_for is None  # The authored request stays strict.
    assert result.workflow.steps[-1].op == "latest"
    assert result.workflow.steps[2].condition == canonical_predicate(lower_expression_predicate(
        condition, frozenset({"classification", "measurement"}),
    ))
    assert [name for _, name, _ in executor.calls] == ["query_objects", "objects", "objects", "objects", "objects"]
    assert [params["objectId"] for broker, _, params in executor.calls if broker == "fink"] == [
        IDS[0], IDS[0], IDS[1], IDS[1],
    ]
    assert result.run.steps[0].latest_walk.cutoff.object_id == IDS[1]
    # Newest A fails quality; C has high quality but the wrong class; D is unknown.
    assert identities(result.portfolios) == [IDS[1]]
    replayed = normalize_workflow_execution(result.staged.execution, graph=graph)
    assert identities(replayed.steps[3].portfolios) == [IDS[1]]
    with pytest.raises(WorkflowExecutionError, match="controlled explicit classification outage"):
        execute_dsl(source, graph=graph, executor=Executor(fail_fink=True), continue_from=None)
