"""Read-only discovery proof agrees with the planner's dynamic-classifier reuse."""

from dataclasses import replace

import pytest

from alertissimo.data_layer.runtime.capability_graph import build_capability_graph, canonical_semantic_noun
from alertissimo.data_layer.runtime.classification_headline import materialize_native_classifications
from alertissimo.data_layer.runtime.recipes import ConstantValueSource, RecipeParameter
from alertissimo.data_layer.runtime.serialization import portfolio_to_dict
from alertissimo.data_layer.representations import (
    InternalEdgeId, InternalExecutionId, InternalExecutionProvenance,
    InternalPortfolioId, InternalRecordId, InternalRecordSource, Portfolio,
    SemanticEdge, SemanticRecord,
)
from alertissimo.orchestration.ir import (
    PruneStep,
    RetrieveClassificationStep,
    RetrieveLightcurveStep,
    RetrievePopulationStep,
    Source,
    TargetSelector,
    WorkflowIR,
)
from alertissimo.orchestration.ir import RecencyStep, WorkflowIR
from stored_ir_fixtures import stored_search as SemanticSearchStep
from alertissimo.orchestration.ir.steps import is_semantic_search
from alertissimo.orchestration.ir.predicates import (
    BooleanPredicate, ComparisonPredicate, NotPredicate, PredicateLiteral,
    SemanticReference, predicate_requires_reference,
)
from alertissimo.orchestration.planner import PlanningAmbiguityError, PlanningDeferredError, plan_workflow
from alertissimo.orchestration.runtime import EndpointPlanRef
from alertissimo.orchestration.normalization import StepPortfolioResult, apply_classification_selection
from alertissimo.orchestration.validation import (
    classification_material_capabilities, validate_step_capabilities,
)


@pytest.fixture(scope="module")
def graph():
    return build_capability_graph()


def intent(origin="lsst"):
    sources = [Source(broker="alerce", origin=origin)]
    predicate = ComparisonPredicate(
        left=SemanticReference(semantic_type="classification", producer="lc_classifier", field_path="best.class"),
        operator="=", right=PredicateLiteral(value="SN"),
    )
    owner = SemanticSearchStep(semantic_type="summary", sources=sources, predicate=predicate)
    consumer = RetrieveClassificationStep(classifier="lc_classifier", sources=sources)
    return owner, consumer


@pytest.mark.parametrize("origin", ["lsst", "ztf"])
def test_discovery_material_is_reused_even_when_fresh_local_selection_is_supported(graph, origin):
    owner, consumer = intent(origin)
    assert validate_step_capabilities(consumer, graph).status == "supported"
    material, = classification_material_capabilities(consumer, (owner,), graph)
    assert material.owner_index == 0
    assert material.source == consumer.sources[0]
    assert material.endpoint.endpoint == "query_objects"
    assert material.record_types == ("classification@{producer}:alerce",)
    run = plan_workflow(WorkflowIR(steps=[owner, consumer]), graph)
    reused, = run.steps[1].endpoint_plans
    assert reused.endpoint == "query_objects"
    assert reused.execution_reuse_from == EndpointPlanRef(step_index=0, plan_index=0)


@pytest.mark.parametrize("origin", ["lsst", "ztf"])
def test_intervening_retrieval_preserves_the_discovery_owner_index(graph, origin):
    owner, consumer = intent(origin)
    retrieval = RetrieveLightcurveStep(sources=consumer.sources)
    material, = classification_material_capabilities(consumer, (owner, retrieval), graph)
    assert material.owner_index == 0
    run = plan_workflow(WorkflowIR(steps=[owner, retrieval, consumer]), graph)
    assert run.steps[2].endpoint_plans[0].execution_reuse_from == EndpointPlanRef(step_index=0, plan_index=0)


@pytest.mark.parametrize("barrier", ["filter", "selection", "lookup", "target", "source", "or", "not"])
@pytest.mark.parametrize("origin", ["lsst", "ztf"])
def test_unproven_context_does_not_supply_material(graph, barrier, origin):
    owner, consumer = intent(origin)
    earlier = (owner,)
    if barrier == "filter":
        earlier += (PruneStep(where=owner.condition),)
    elif barrier == "selection":
        earlier = tuple(WorkflowIR(steps=[owner, RecencyStep(count=1)]).steps)
    elif barrier == "lookup":
        earlier = (RetrievePopulationStep(target=TargetSelector(ids=["1"], kind="object"), sources=consumer.sources),)
    elif barrier == "target":
        consumer = consumer.model_copy(update={"target": TargetSelector(ids=["1"], kind="object")})
    elif barrier == "source":
        consumer = consumer.model_copy(update={"sources": [Source(origin="lsst")]})
    elif barrier == "or":
        earlier = (owner.model_copy(update={"where": BooleanPredicate(
            operator="or", operands=(owner.condition, owner.condition),
        )}),)
    else:
        earlier = (owner.model_copy(update={"where": NotPredicate(operand=owner.condition)}),)
    assert classification_material_capabilities(consumer, earlier, graph) == ()


@pytest.mark.parametrize("change", ["page_limit", "class_filter", "missing_meaning", "excluded_value"])
def test_composed_retrieval_reuse_requires_declared_producer_selectors(graph, change):
    owner, consumer = intent("ztf")
    recipe = next(r for r in graph.recipe_capabilities
                  if (r.broker, r.origin, r.op) == ("alerce", "ztf", "get_classification"))
    if change in {"page_limit", "class_filter"}:
        parameter, value = ("page_size", 1) if change == "page_limit" else ("class_name", "SN")
        call = recipe.calls[1]
        changed = replace(recipe, calls=(recipe.calls[0], replace(
            call, params=call.params + (RecipeParameter(parameter, ConstantValueSource(value)),),
        ), *recipe.calls[2:]))
        graph = replace(graph, recipe_capabilities=tuple(
            changed if r == recipe else r for r in graph.recipe_capabilities
        ))
    else:
        bindings = []
        for binding in graph.request_constraint_capabilities:
            if (binding.broker, binding.origin, binding.endpoint, binding.parameter) == (
                "alerce", "ztf", "query_objects", "classifier",
            ):
                if change == "missing_meaning":
                    continue
                binding = replace(binding, values=("other_model",))
            bindings.append(binding)
        graph = replace(graph, request_constraint_capabilities=tuple(bindings))
    assert validate_step_capabilities(consumer, graph).status == "supported"
    assert classification_material_capabilities(consumer, (owner,), graph) == ()
    plans = plan_workflow(WorkflowIR(steps=[owner, consumer]), graph).steps[1].endpoint_plans
    assert len(plans) == 3
    assert all(plan.execution_reuse_from is None for plan in plans)


@pytest.mark.parametrize("change", ["outputs", "constants", "ambiguous"])
def test_owned_call_contract_limits_read_only_and_planner_proof(graph, change):
    owner, consumer = intent()
    recipes = []
    for recipe in graph.recipe_capabilities:
        # intent() is unwindowed. Its owned-call proof must not mutate the
        # separate temporal alternatives, which can require history calls.
        if ((recipe.broker, recipe.origin, recipe.op) != ("alerce", "lsst", "semantic_search")
            or recipe.time_selection is not None):
            recipes.append(recipe)
            continue
        call, = recipe.calls
        if change == "outputs":
            call = replace(call, outputs=tuple(
                output for output in call.outputs
                if canonical_semantic_noun(output.semantic_record_type) != "classification"
            ))
        elif change == "constants":
            call = replace(call, params=call.params + (RecipeParameter("page_size", ConstantValueSource(100)),))
        recipes.append(replace(recipe, calls=(call,)))
        if change == "ambiguous":
            recipes.append(replace(recipe, alternative_index=1))
    graph = replace(graph, recipe_capabilities=tuple(recipes))
    assert classification_material_capabilities(consumer, (owner,), graph) == ()
    if change != "ambiguous":
        run = plan_workflow(WorkflowIR(steps=[owner, consumer]), graph)
        assert run.steps[1].endpoint_plans[0].endpoint == "query_probabilities"
        assert run.steps[1].endpoint_plans[0].execution_reuse_from is None
    else:
        with pytest.raises(PlanningAmbiguityError):
            plan_workflow(WorkflowIR(steps=[owner, consumer]), graph)


def test_positive_reference_proof_preserves_qualifiers_and_conjunctions():
    owner, consumer = intent()
    requirement = SemanticReference(semantic_type="classification", producer=consumer.classifier)
    assert predicate_requires_reference(owner.condition, requirement)
    assert predicate_requires_reference(BooleanPredicate(
        operator="and", operands=(owner.condition, owner.condition),
    ), requirement)
    assert not predicate_requires_reference(owner.condition, requirement.model_copy(update={"producer": "other"}))
    assert not predicate_requires_reference(owner.condition, requirement.model_copy(update={"channel": "other"}))


@pytest.fixture
def classification_portfolios():
    portfolios = []
    for broker, origin in (("alerce", "ztf"), ("alerce", "lsst"), ("fink", "ztf")):
        prefix = f"{broker}:{origin}"
        execution_id = InternalExecutionId(f"execution:{prefix}")
        source = InternalRecordSource(execution_id, "probabilities", "$[0]", 0)
        identifier = InternalPortfolioId(f"portfolio:{prefix}")
        # No summary here: these independent records exercise source scoping
        # without implying cross-survey candidate ownership.
        records = tuple(SemanticRecord(
            InternalRecordId(f"{prefix}:{model}"), f"classification@{model}:{broker}",
            {"provenance.producer.name": model}, source,
        ) for model in ("lc_classifier", "other_classifier"))
        edges = (
            SemanticEdge(InternalEdgeId(f"{prefix}:keep"), "--related_to--", identifier, InternalPortfolioId(f"portfolio:{prefix}:related")),
            SemanticEdge(InternalEdgeId(f"{prefix}:drop"), "--related_to--", records[0].internal_record_id, records[1].internal_record_id),
        )
        portfolios.append(Portfolio(
            identifier, records=records, edges=edges,
            executions=(InternalExecutionProvenance(execution_id, broker, origin, "probabilities"),),
        ))
    return tuple(portfolios)


def test_local_classifier_selection_preserves_other_sources_edges_and_prior_snapshots(classification_portfolios):
    portfolios = classification_portfolios
    original_records = tuple(portfolio.records for portfolio in portfolios)
    expected = tuple(materialize_native_classifications(portfolio) for portfolio in portfolios)
    view = StepPortfolioResult(1, (), tuple(portfolios))
    step = RetrieveClassificationStep(classifier="lc_classifier", sources=[Source(broker="alerce", origin="ztf")])
    selected = apply_classification_selection(step, view)
    actual, lsst, fink = selected.portfolios
    assert actual.records == expected[0].records[:1]
    assert actual.internal_portfolio_id != portfolios[0].internal_portfolio_id
    assert actual.executions == portfolios[0].executions
    assert len(actual.edges) == 1
    assert actual.edges[0].subject == actual.internal_portfolio_id
    assert actual.edges[0].target == portfolios[0].edges[0].target
    assert lsst == expected[1] and fink == expected[2]
    assert view.portfolios[0] is portfolios[0]
    assert len(view.portfolios[0].records) == len(view.portfolios[0].edges) == 2
    for portfolio, records in zip(view.portfolios, original_records):
        assert all(actual is original for actual, original in zip(portfolio.records, records))
        assert all(dict(record.fields) == {"provenance.producer.name": record.get("provenance.producer.name")}
                   for record in records)


@pytest.mark.parametrize("broker", ["alerce", "lasair"])
def test_classification_selection_and_derivation_do_not_mutate_input_portfolios(classification_portfolios, broker):
    # ALeRCE exercises record removal; Lasair exercises the no-removal path.
    view = StepPortfolioResult(1, (), classification_portfolios)
    snapshots = tuple(portfolio_to_dict(portfolio) for portfolio in view.portfolios)
    records = tuple(portfolio.records for portfolio in view.portfolios)
    edges = tuple(portfolio.edges for portfolio in view.portfolios)
    step = RetrieveClassificationStep(classifier="lc_classifier", sources=[Source(broker=broker, origin="ztf")])
    selected = apply_classification_selection(step, view)
    for portfolio in (*view.portfolios, *selected.portfolios):
        materialize_native_classifications(portfolio)
    assert tuple(portfolio_to_dict(portfolio) for portfolio in view.portfolios) == snapshots
    for portfolio, original_records, original_edges in zip(view.portfolios, records, edges):
        assert portfolio.records is original_records
        assert portfolio.edges is original_edges
    selected_snapshots = tuple(portfolio_to_dict(portfolio) for portfolio in selected.portfolios)
    apply_classification_selection(step, selected)
    assert tuple(portfolio_to_dict(portfolio) for portfolio in selected.portfolios) == selected_snapshots
