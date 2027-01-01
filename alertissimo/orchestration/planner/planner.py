"""Deterministically select registered endpoints for provider-facing IR steps.

Capability validation determines *what can* satisfy an intent; this planner chooses
endpoint identities, records predicate realization, and may prove either that a
later semantic retrieval can reuse an earlier candidate-search execution or that a
new invocation can be bound from an earlier semantic candidate view. WorkflowIR
Steps remain distinct in every case.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import filters_retrieved_population, without_native_queries, is_search, is_lookup, is_cone, endpoint_time_context, recipe_op, retrieval_sources, with_condition

import re
from collections.abc import Mapping

from alertissimo.data_layer.execution.policy import ExecutionPolicy, load_execution_policy
from alertissimo.data_layer.transforms.sql import lasair_summary_columns

from alertissimo.data_layer.runtime.recipes import (
    CallValueSource, ConstantValueSource, EncoderValueSource, RecipeCall, RecipeCapability,
    StepValueSource, LatestSelectionCapability, SqlJoinCapability,
)

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    RequestConstraintCapability,
    canonical_semantic_noun,
)
from alertissimo.orchestration.ir.steps import (
    RetrievePopulationStep,
    ConfirmStep,
    DeriveStep,
    ExportStep,
    PruneStep,
    RecencyStep,
    RetrieveClassificationStep,
    RetrieveForcedPhotometryStep,
    RetrieveLightcurveStep,
    RetrieveMeasurementStep,
    EnrichStep,
    DeriveLightcurveStep,
    MatchStep,
    MonitorStep,
    NotifyStep,
    Step,
)
from alertissimo.orchestration.ir.models import (
    CLAUSE_CONDITION_VERSION,
    DELIVERY_LANGUAGE_VERSION,
    VALUE_QUANTIFICATION_VERSION,
    WorkflowIR,
)
from alertissimo.orchestration.ir.operations import (
    Source,
    TargetSelector,
)
from alertissimo.orchestration.ir.predicates import (
    ExistsPredicate, SemanticReference, and_predicates,
    predicate_requires_reference as _predicate_requires_reference,
    iter_semantic_references,
)
from alertissimo.orchestration.runtime.models import (
    CandidateInputRef,
    EndpointPlan,
    EndpointPlanRef,
    MaterialInputRef,
    PlanCandidateInputRef,
    PredicateRealization,
    StepRun,
    StepRunState,
    WorkflowRun,
)
from alertissimo.orchestration.validation import (
    has_whole_query_route,
    CapabilityValidationResult,
    SourceCapabilityResult,
    classification_material_capabilities,
    event_material_capabilities,
    collection_workflow_issues,
    confirmation_voice_issues,
    predicate_material_gaps,
    initial_discovery_steps,
    alternative_discovery_sources,
    population_route_note,
    population_routes,
    native_selection_params,
    retrieval_record_requirement as _get_record_requirement,
    validate_step_capabilities,
)

from .predicate_realization import realize_predicate, discovery_predicate_variants


class PlanningError(ValueError):
    """Base class for failures to select a physical endpoint identity."""


class PlanningAmbiguityError(PlanningError):
    """Raised when selection would require an as-yet undefined ranking policy."""


class UnsupportedStepError(PlanningError):
    """Raised when registry capabilities cannot satisfy a provider-facing step."""


class PlanningDeferredError(PlanningError):
    """Raised when safe planning depends on capability semantics not yet modeled."""


class PendingExecutionError(PlanningDeferredError):
    """An admitted workflow uses a clause whose execution is pending."""


class BatchRunnerRequiredError(PlanningError):
    """A repeating program must be handed to the batch runner."""


class PlanningNotApplicableError(PlanningError):
    """Raised for a local/orchestration step that needs no provider endpoint."""


_DYNAMIC_QUALIFIER = re.compile(r"^\{[^{}]+\}$")


def _source_text(source: Source | None) -> str:
    if source is None:
        return "unconstrained"
    return f"broker={source.broker or '*'}, origin={source.origin or '*'}"


def _candidate_text(candidates: tuple[EndpointCapability, ...]) -> str:
    return ", ".join(
        f"{item.broker}/{item.origin}/{item.endpoint}" for item in candidates
    )


def _context(result: CapabilityValidationResult) -> str:
    semantic = (
        f", semantic_type={result.semantic_type!r}"
        if result.semantic_type is not None
        else ""
    )
    return f"operation={result.operation!r}{semantic}"


def _unsupported(result: CapabilityValidationResult) -> UnsupportedStepError:
    failures = "; ".join(
        f"{_source_text(item.source)}: {item.reason}"
        for item in result.source_results
        if item.status == "unsupported"
    )
    return UnsupportedStepError(
        f"unsupported provider step ({_context(result)}): {failures or result.reason}"
    )


def _select_one(
    result: CapabilityValidationResult, source_result: SourceCapabilityResult
) -> EndpointCapability:
    candidates = source_result.candidates
    if len(candidates) != 1:
        recipes = ", ".join(
            f"{recipe.broker}/{recipe.origin}/recipe[{recipe.alternative_index}]"
            for recipe in source_result.recipes
        )
        raise PlanningAmbiguityError(
            f"ambiguous provider endpoint ({_context(result)}, "
            f"source={_source_text(source_result.source)}); candidates: "
            f"{_candidate_text(candidates)}" + (f"; recipes: {recipes}" if recipes else "")
        )
    return candidates[0]


def _recipe_assignments(call: RecipeCall, *, plan_offset: int, step: Step) -> dict:
    """Carry value sources to the binder; never encode values during planning."""
    def physical_literal(value):
        if isinstance(value, Mapping):
            return {key: physical_literal(item) for key, item in value.items()}
        if isinstance(value, tuple):
            return [physical_literal(item) for item in value]
        return value

    sources, constants = {}, {}
    if is_search(step) and step.recency is not None and call.latest_selection is not None:
        constants.update({item.parameter: item.source.value for item in call.latest_selection.params})
    dependency = None
    for parameter in call.params:
        value = parameter.source
        if isinstance(value, ConstantValueSource):
            literal = physical_literal(value.value)
            if parameter.parameter in constants and constants[parameter.parameter] != literal:
                raise PlanningError(f"conflicting planned parameter {parameter.parameter!r}: recipe and selection binding")
            constants[parameter.parameter] = literal
        elif isinstance(value, StepValueSource):
            sources[parameter.parameter] = value.path
        elif isinstance(value, CallValueSource):
            sources[parameter.parameter] = "target_id"
            dependency = PlanCandidateInputRef(plan_index=plan_offset + value.call_index)
        elif isinstance(value, EncoderValueSource) and all(
            isinstance(item, StepValueSource) for _, item in value.inputs
        ):
            sources[parameter.parameter] = {
                operand: item.path for operand, item in value.inputs
            }
        else:
            raise PlanningDeferredError("recipe cannot bind these encoder inputs")
    return {
        "parameter_sources": sources, "request_params": constants,
        "candidate_input_from_plan": dependency, "required": call.required,
    }


def _require_discovery_residual_material(call: RecipeCall, plan: EndpointPlan) -> None:
    """Do not prune discovery against evidence that a later call must supply.

    Recipe outputs are call-specific, including declared SQL projections. A
    mapping elsewhere in the provider/recipe is not material on this execution.
    Material-aware scheduling is a separate planner extension; until then an
    unproven dependency must fail planning rather than yield a false empty view.
    """
    realization = plan.predicate_realization
    if realization is None or realization.residual is None:
        return

    missing = predicate_material_gaps(realization.residual, call.outputs, broker=plan.broker)
    if missing:
        raise PlanningDeferredError(
            "discovery residual requires material unavailable from its discovery call "
            f"({plan.broker}/{plan.origin}/{plan.endpoint}): {missing!r}; "
            "evaluating it before the required retrieval would change candidate selection"
        )


def _recipe_plans(
    step: Step, recipe: RecipeCapability, validation: CapabilityValidationResult,
    graph: CapabilityGraph, *, plan_offset: int,
) -> tuple[EndpointPlan, ...]:
    """Expand authored calls in order using existing physical plan dependencies."""
    predicate = step.condition
    variants = discovery_predicate_variants(predicate) if is_search(step) and predicate is not None else ()
    if len(variants) > 1:
        plans = []
        for variant in variants:
            endpoint = next(item for item in graph.endpoints_for(recipe.broker, recipe.origin)
                            if item.endpoint == recipe.calls[0].endpoint)
            realization = realize_predicate(variant, endpoint=endpoint, graph=graph,
                                             constraints=recipe.calls[0].predicate_bindings,
                                             sql_join=recipe.calls[0].sql_join)
            if realization.pushdown is None:
                raise PlanningDeferredError("every native union branch requires declared search narrowing")
            plans.extend(_recipe_plans(with_condition(step, variant), recipe,
                                       validation, graph, plan_offset=plan_offset + len(plans)))
        return tuple(plans)
    endpoints = {
        endpoint.endpoint: endpoint
        for endpoint in graph.endpoints_for(recipe.broker, recipe.origin)
    }
    from alertissimo.orchestration.runtime.models import TimeSelectionRealization, LatestSelectionRealization

    def time_realization(temporal):
        return TimeSelectionRealization(
            mode=temporal.mode, method=temporal.method,
            evidence_plan_index=plan_offset + temporal.call_index,
            payload=temporal.payload, complete=temporal.complete, time_scale=temporal.time_scale,
            payload_path=temporal.payload_path,
            required_payload_paths={plan_offset + index: path for index, path in temporal.required_payload_paths},
            response_identity=temporal.response_identity,
            target_parameter=temporal.target_parameter,
            target_collection=temporal.target_collection,
            detection_identity=temporal.detection_identity,
            reduction=temporal.reduction,
        ) if temporal is not None else None

    temporal = recipe.time_selection
    plans = tuple(
        _endpoint_plan(
            step, endpoints[call.endpoint], validation, graph,
            predicate_constraints=call.predicate_bindings,
            sql_join=call.sql_join,
            realize_search_predicate=index == 0,
            selection_binding=recipe.latest_selection if index == 0 else None,
        ).model_copy(
            update={**_recipe_assignments(call, plan_offset=plan_offset, step=step),
                    "latest_selection": LatestSelectionRealization(
                        evidence_plan_index=plan_offset + recipe.latest_selection.call_index,
                        discovery_identity=recipe.latest_selection.discovery_identity,
                        evidence_identity=recipe.latest_selection.evidence_identity,
                        recency_field=recipe.latest_selection.recency_field,
                        history=time_realization(recipe.latest_selection.history),
                        discovery_partition=recipe.latest_selection.discovery_partition,
                        evidence_partition=recipe.latest_selection.evidence_partition,
                    ) if (index == 0 and recipe.latest_selection is not None and recipe.latest_selection.call_index > 0
                          and getattr(step, "recency", None) is not None) else None,
                    "time_selection": time_realization(temporal) if index == 0 and temporal is not None else None}
        )
        for index, call in enumerate(recipe.calls)
    )
    if (recipe.latest_selection is not None and recipe.latest_selection.history is not None
        and not recipe.calls[0].predicate_bindings):
        # Complete mixed-survey iterators still need this pair's mapped object
        # identity before a candidate can request its own identified history.
        root = plans[0]
        guard = ExistsPredicate(reference=SemanticReference(
            semantic_type="summary", producer=root.origin, channel=root.broker,
            field_path="identity.object_id"))
        realization = root.predicate_realization
        realized = (realization.model_copy(update={"residual": and_predicates((realization.residual, guard))})
                    if realization is not None else PredicateRealization(residual=guard))
        plans = (root.model_copy(update={"predicate_realization": realized}), *plans[1:])
    for plan in plans:
        _check_plan_constants(plan, graph)
    _require_discovery_residual_material(recipe.calls[0], plans[0])
    return plans


def _check_plan_constants(plan, graph):
    realization = plan.predicate_realization
    if realization is None:
        return plan
    from .predicate_realization import _constant_parameter_names, _constraint_lookup
    names = _constant_parameter_names(realization.pushdown, _constraint_lookup(graph, plan, None),
                                      endpoint=plan, graph=graph)
    for name, value in realization.params.items():
        if name in plan.request_params and plan.request_params[name] != value:
            raise PlanningError(f"conflicting planned parameter {name!r} for "
                                f"{plan.broker}/{plan.origin}/{plan.endpoint}: predicate and recipe/selection binding")
        if name in names and plan.parameter_sources is not None and name in plan.parameter_sources:
            raise PlanningError(f"conflicting planned parameter {name!r} for "
                                f"{plan.broker}/{plan.origin}/{plan.endpoint}: predicate and recipe source")
    return plan


def _endpoint_plan(
    step: Step,
    endpoint: EndpointCapability,
    validation: CapabilityValidationResult,
    graph: CapabilityGraph,
    *,
    predicate_constraints: tuple[RequestConstraintCapability, ...] | None = None,
    sql_join: SqlJoinCapability | None = None,
    realize_search_predicate: bool = True,
    selection_binding: LatestSelectionCapability | None = None,
) -> EndpointPlan:
    realization = None
    if realize_search_predicate and is_search(step) and step.condition is not None:
        realization = realize_predicate(
            step.condition,
            endpoint=endpoint,
            graph=graph,
            constraints=predicate_constraints,
            sql_join=sql_join,
        )
    request_params = {}
    recency_time_scale = "utc"
    if realize_search_predicate and is_search(step) and step.recency is not None:
        binding = selection_binding or graph.latest_selection_for(endpoint.broker, endpoint.origin, endpoint.endpoint)
        if binding is None:
            raise PlanningDeferredError("latest has no declared discovery selection contract")
        request_params = {item.parameter: item.source.value for item in binding.params}
        recency_time_scale = binding.time_scale
    return _check_plan_constants(EndpointPlan(
        broker=endpoint.broker,
        origin=endpoint.origin,
        endpoint=endpoint.endpoint,
        semantic_type=validation.semantic_type,
        predicate_realization=realization,
        request_params=request_params,
        recency_time_scale=recency_time_scale,
    ), graph)


def _native_filter_plans(step: Step, graph: CapabilityGraph) -> tuple[EndpointPlan, ...]:
    if not filters_retrieved_population(step):
        return ()
    return tuple(
        plan.model_copy(update={"native_filter_text": query.text})
        for query in step.native_queries
        for plan in plan_step(PruneStep(where=query), graph)
    )


def plan_step(step: Step, graph: CapabilityGraph, *, plan_offset: int = 0) -> tuple[EndpointPlan, ...]:
    """Select provider endpoints and realize search predicates per endpoint."""
    if filters_retrieved_population(step):
        return (*plan_step(without_native_queries(step), graph, plan_offset=plan_offset),
                *_native_filter_plans(step, graph))
    validation = validate_step_capabilities(step, graph)
    if validation.status == "not_applicable":
        if isinstance(step, DeriveStep):
            return ()
        raise PlanningNotApplicableError(
            f"provider endpoint planning is not applicable ({_context(validation)}): "
            f"{validation.reason}"
        )
    if validation.status == "deferred":
        failures = "; ".join(
            f"{_source_text(item.source)}: {item.reason}"
            for item in validation.source_results if item.status == "deferred"
        )
        raise PlanningDeferredError(
            f"provider endpoint planning is deferred ({_context(validation)}): "
            f"{failures or validation.reason}"
        )
    if validation.status == "unsupported":
        raise _unsupported(validation)

    plans: list[EndpointPlan] = []
    for source_result in validation.source_results:
        endpoint = _select_one(validation, source_result)
        if isinstance(step, (RetrievePopulationStep, PruneStep)) and step.native_query is not None and not has_whole_query_route(step, graph):
            plans.append(_check_plan_constants(EndpointPlan(
                broker=endpoint.broker, origin=endpoint.origin, endpoint=endpoint.endpoint,
                semantic_type="summary", parameter_sources={},
                request_params=native_selection_params(step.native_query_for(endpoint.broker, endpoint.origin).text, endpoint),
                recency_time_scale="tai" if endpoint.origin == "lsst" else "utc",
            ), graph))
        elif source_result.recipes:
            recipe, = source_result.recipes
            plans.extend(_recipe_plans(
                step, recipe, validation, graph, plan_offset=plan_offset + len(plans),
            ))
        else:
            plans.append(_endpoint_plan(step, endpoint, validation, graph))
    return tuple(plans)


def _semantic_record_producer(record_type: str) -> str | None:
    _, at, qualifiers = record_type.partition("@")
    if not at:
        return None
    producer, _, _ = qualifiers.partition(":")
    return producer or None


def _candidate_record_types(
    step: RetrievePopulationStep, plan: EndpointPlan, graph: CapabilityGraph,
) -> tuple[str, ...]:
    """Use the selected required call's outputs for recipe-owned discovery."""
    if not plan.required:
        return ()
    if not graph.query_recipes(op=recipe_op(step), broker=plan.broker, origin=plan.origin):
        # Preserve compatibility only for operation/source pairs without recipes.
        return tuple(record.semantic_record_type for record in graph.records_for_endpoint(
            plan.broker, plan.origin, plan.endpoint,
        ))

    validation = validate_step_capabilities(step, graph)
    if validation.status != "supported":
        return ()
    plan_offset = 0
    record_types = []
    for result in validation.source_results:
        if result.recipes:
            if len(result.recipes) != 1:
                return ()
            recipe, = result.recipes
            if (recipe.broker, recipe.origin) == (plan.broker, plan.origin):
                for call in recipe.calls:
                    if call.endpoint != plan.endpoint or not call.required:
                        continue
                    assignments = _recipe_assignments(call, plan_offset=plan_offset, step=step)
                    if all(getattr(plan, key) == value for key, value in assignments.items()):
                        record_types.extend(output.semantic_record_type for output in call.outputs)
            plan_offset += len(recipe.calls)
        else:
            plan_offset += 1
    # An unmatched owned call must never borrow legacy endpoint-family evidence.
    return tuple(dict.fromkeys(record_types))


def _candidate_execution_guarantees(
    candidate_step: RetrievePopulationStep,
    candidate_plan: EndpointPlan,
    consumer_step: EnrichStep,
    consumer_plan: EndpointPlan,
    graph: CapabilityGraph,
    *,
    consumer_index: int | None = None,
) -> bool:
    # Other surveys do not feed this plan. Multiple brokers within its survey
    # can add objects absent from this particular discovery stream, however.
    if len({source.broker for source in candidate_step.sources
            if source.origin in (None, consumer_plan.origin)}) > 1:
        return False
    requirement = _get_record_requirement(consumer_step)
    if requirement is None:
        return False
    if is_search(candidate_step) and candidate_step.recency is not None and (
        consumer_index is None or candidate_step.recency.after is None
        or consumer_index > candidate_step.recency.after
    ):
        # The full discovery execution contains candidates excluded by global
        # selection. Bind selected IDs until reuse can carry that semantic view.
        return False
    # Mapped fields do not establish what an authored projection requested.
    if candidate_plan.request_params != consumer_plan.request_params:
        return False
    if (
        candidate_plan.broker,
        candidate_plan.origin,
        candidate_plan.endpoint,
    ) != (
        consumer_plan.broker,
        consumer_plan.origin,
        consumer_plan.endpoint,
    ):
        return False

    matching = tuple(
        record_type
        for record_type in _candidate_record_types(candidate_step, candidate_plan, graph)
        if canonical_semantic_noun(record_type) == requirement.semantic_type
    )
    if not matching:
        return False

    if requirement.producer is None:
        return True

    for record_type in matching:
        producer = _semantic_record_producer(record_type)
        if producer == requirement.producer:
            return True
        if (
            producer is not None
            and _DYNAMIC_QUALIFIER.fullmatch(producer)
            and is_search(candidate_step)
            and _predicate_requires_reference(candidate_step.condition, requirement)
        ):
            return True
    return False


def _capability_for_plan(
    graph: CapabilityGraph, plan: EndpointPlan
) -> EndpointCapability:
    matches = tuple(
        endpoint
        for endpoint in graph.endpoint_capabilities
        if (
            endpoint.broker,
            endpoint.origin,
            endpoint.endpoint,
        ) == (
            plan.broker,
            plan.origin,
            plan.endpoint,
        )
    )
    if len(matches) != 1:
        raise PlanningDeferredError(
            "selected endpoint cannot be resolved uniquely in the capability graph: "
            f"{plan.broker}/{plan.origin}/{plan.endpoint}"
        )
    return matches[0]


def _can_bind_candidate_ids(
    candidate_step: RetrievePopulationStep,
    consumer_plan: EndpointPlan,
    graph: CapabilityGraph,
) -> bool:
    endpoint = _capability_for_plan(graph, consumer_plan)
    if "target_id" not in endpoint.binding_roles:
        return False
    # Collection endpoints bind once. Singular endpoints are realized as one
    # physical call per surviving ID by the binder/runtime alignment layer.
    return True


def _mark_candidate_dependencies(
    workflow: WorkflowIR,
    planned_steps: tuple[StepRun, ...],
    graph: CapabilityGraph,
) -> tuple[StepRun, ...]:
    """Mark candidate and semantic-material lineage through one staged workflow."""

    rewritten = list(planned_steps)
    active_search_index: int | None = None
    current_candidate_index: int | None = None
    current_material_index: int | None = None

    companion_indices = workflow.counterpart_populations()
    for step_index, step in enumerate(workflow.steps):
        if step_index in companion_indices and workflow.steps[companion_indices[step_index]].pairwise:
            continue  # The Match owns this population's cones, including when it is declared first.
        if isinstance(step, RecencyStep) or step_index in companion_indices:
            if current_material_index is None:
                raise PlanningNotApplicableError(f"{step.op} requires earlier material")
            rewritten[step_index] = rewritten[step_index].model_copy(update={
                "material_input_from": MaterialInputRef(step_index=current_material_index),
            })
            if isinstance(step, RecencyStep):
                current_candidate_index = current_material_index = step_index
            continue
        if isinstance(step, RetrievePopulationStep):
            active_search_index = step_index
            current_candidate_index = step_index
            current_material_index = step_index
            continue

        if isinstance(step, PruneStep):
            if active_search_index is None or current_material_index is None:
                raise PlanningNotApplicableError(
                    f"filter step_index {step_index} requires an earlier materialized "
                    "candidate view"
                )
            source = CandidateInputRef(step_index=current_material_index)
            physical = step.native_query is not None
            rewritten[step_index] = rewritten[step_index].model_copy(
                update={
                    "candidate_input_from": None if physical else source,
                    "material_input_from": MaterialInputRef(step_index=current_material_index) if physical else None,
                    "endpoint_plans": tuple(plan.model_copy(update={"candidate_input_from": source})
                                            for plan in rewritten[step_index].endpoint_plans),
                }
            )
            current_candidate_index = step_index
            current_material_index = step_index
            continue

        if isinstance(step, MatchStep):
            if step.pairwise:
                owners = workflow.match_population_indices(step_index)
                inputs = workflow.match_input_indices(step_index)
                bound_members = [(owner, input_index) for owner, input_index in zip(owners, inputs)
                                 if owner not in workflow.match_probe_indices(step_index)]
                if not bound_members:
                    raise PlanningDeferredError("match requires at least one bounded population")
                active_search_index, current_material_index = bound_members[0]
            if active_search_index is None or current_material_index is None:
                raise PlanningNotApplicableError(
                    f"match step_index {step_index} requires an earlier materialized "
                    "candidate view"
                )
            rewritten[step_index] = rewritten[step_index].model_copy(
                update={
                    "candidate_input_from": CandidateInputRef(
                        step_index=current_material_index
                    )
                }
            )
            if retrieval_sources(step):
                rewritten[step_index] = rewritten[step_index].model_copy(update={
                    "endpoint_plans": tuple(plan.model_copy(update={
                        "candidate_input_from": CandidateInputRef(step_index=current_material_index)
                    }) if plan.candidate_input_from_plan is None else plan
                        for plan in rewritten[step_index].endpoint_plans),
                })
            current_candidate_index = step_index
            current_material_index = step_index
            continue

        if isinstance(step, (DeriveStep, ExportStep, NotifyStep)):
            if current_material_index is None:
                raise PlanningNotApplicableError(
                    f"{step.op} step_index {step_index} requires an earlier materialized view"
                )
            rewritten[step_index] = rewritten[step_index].model_copy(
                update={
                    "material_input_from": MaterialInputRef(
                        step_index=current_material_index
                    )
                }
            )
            current_material_index = step_index
            continue

        if active_search_index is None:
            if rewritten[step_index].endpoint_plans:
                current_material_index = step_index
            continue

        search_step = workflow.steps[active_search_index]
        if not isinstance(search_step, RetrievePopulationStep):
            active_search_index = None
            current_candidate_index = None
            current_material_index = (
                step_index if rewritten[step_index].endpoint_plans else None
            )
            continue

        if isinstance(step, ConfirmStep) and step.target is None:
            if current_candidate_index is None or current_material_index is None:
                raise PlanningNotApplicableError(
                    f"confirm step_index {step_index} requires an earlier materialized "
                    "candidate view"
                )
            current_run = rewritten[step_index]
            current_plans: list[EndpointPlan] = []
            for plan in current_run.endpoint_plans:
                if not _can_bind_candidate_ids(search_step, plan, graph):
                    endpoint = _capability_for_plan(graph, plan)
                    cardinality = (
                        "a singular target binding"
                        if "target_id" in endpoint.binding_roles
                        else "no target_id binding"
                    )
                    raise PlanningDeferredError(
                        "candidate confirmation requires runtime binding from the "
                        f"current candidate identities, but {endpoint.broker}/"
                        f"{endpoint.origin}/{endpoint.endpoint} has {cardinality}"
                    )
                current_plans.append(
                    plan.model_copy(
                        update={
                            "candidate_input_from": CandidateInputRef(
                                step_index=current_candidate_index
                            )
                        }
                    )
                )
            rewritten[step_index] = current_run.model_copy(
                update={
                    "endpoint_plans": tuple(current_plans),
                    "material_input_from": MaterialInputRef(
                        step_index=current_material_index
                    ),
                }
            )
            current_candidate_index = step_index
            current_material_index = step_index
            continue

        if not isinstance(step, EnrichStep) or getattr(step, "target", None) is not None:
            active_search_index = None
            current_candidate_index = None
            current_material_index = (
                step_index if rewritten[step_index].endpoint_plans else None
            )
            continue

        requirement = _get_record_requirement(step)
        recipe_target_input = any(
            path == ("target", "ids")
            for plan in rewritten[step_index].endpoint_plans
            for path in (plan.parameter_sources or {}).values()
        )
        if requirement is None and not recipe_target_input and not any(
            plan.execution_reuse_from is not None for plan in rewritten[step_index].endpoint_plans
        ):
            active_search_index = None
            current_candidate_index = None
            current_material_index = (
                step_index if rewritten[step_index].endpoint_plans else None
            )
            continue

        if current_candidate_index is None or current_material_index is None:
            active_search_index = None
            current_candidate_index = None
            current_material_index = (
                step_index if rewritten[step_index].endpoint_plans else None
            )
            continue

        search_run = rewritten[active_search_index]
        current_run = rewritten[step_index]
        current_plans: list[EndpointPlan] = []

        for consumer_plan in current_run.endpoint_plans:
            if consumer_plan.execution_reuse_from is not None:
                current_plans.append(consumer_plan)
                continue
            owner_index = None
            subset_of_search = (
                workflow.dsl_version >= CLAUSE_CONDITION_VERSION
                and all(isinstance(item, (EnrichStep, PruneStep, ConfirmStep, DeriveStep, DeriveLightcurveStep))
                        for item in workflow.steps[active_search_index + 1:step_index])
            )
            if current_candidate_index == active_search_index or subset_of_search:
                owner_index = next(
                    (
                        plan_index
                        for plan_index, search_plan in enumerate(search_run.endpoint_plans)
                        if _candidate_execution_guarantees(
                            search_step,
                            search_plan,
                            step,
                            consumer_plan,
                            graph,
                            consumer_index=step_index,
                        )
                    ),
                    None,
                )
            if owner_index is not None:
                current_plans.append(
                    consumer_plan.model_copy(
                        update={
                            "execution_reuse_from": EndpointPlanRef(
                                step_index=active_search_index,
                                plan_index=owner_index,
                            )
                        }
                    )
                )
                continue

            if any(isinstance(path, tuple) and path[:1] == ("candidate",)
                   for path in (consumer_plan.parameter_sources or {}).values()):
                current_plans.append(consumer_plan.model_copy(update={
                    "candidate_input_from": CandidateInputRef(step_index=current_material_index)}))
                continue

            if not _can_bind_candidate_ids(search_step, consumer_plan, graph):
                endpoint = _capability_for_plan(graph, consumer_plan)
                cardinality = (
                    "a singular target binding"
                    if "target_id" in endpoint.binding_roles
                    else "no target_id binding"
                )
                raise PlanningDeferredError(
                    "candidate enrichment requires runtime binding from the current "
                    f"candidate identities, but {endpoint.broker}/{endpoint.origin}/"
                    f"{endpoint.endpoint} has {cardinality}"
                )

            current_plans.append(
                consumer_plan.model_copy(
                    update={
                        "candidate_input_from": CandidateInputRef(
                            step_index=current_candidate_index
                        )
                    }
                )
            )

        rewritten[step_index] = current_run.model_copy(
            update={
                "endpoint_plans": tuple(current_plans),
                "material_input_from": MaterialInputRef(
                    step_index=current_material_index
                ),
            }
        )
        current_material_index = step_index
        if step.evidence_for is not None or step.condition is not None:
            # A folded prune has the same downstream selection boundary as a
            # standalone prune. Automatic evidence may also eliminate candidates.
            current_candidate_index = step_index

    return tuple(rewritten)



def _mark_discovery_evidence(workflow, steps, graph, *, previous_count=0):
    """Declare pair-local evidence inputs without replacing physical call ownership."""
    from alertissimo.data_layer.runtime.classification_headline import headline_search_predicate
    from alertissimo.orchestration.ir.predicates import ComparisonPredicate
    from .predicate_realization import discovery_predicate_variants

    if workflow.dsl_version < 9:
        return steps  # The optional format extension is absent in saved older plans.
    initial_routes = initial_discovery_steps(workflow, graph)
    rewritten = list(steps)
    discovery = None
    question = None
    for index, step in enumerate(workflow.steps):
        if is_search(step):
            single_source = (len(retrieval_sources(step)) == 1 and step.native_query is None
                             and workflow.population_evidence_end(index) > index)
            discovery = index if single_source or index == 0 and initial_routes is not None else None
            question = None
        if discovery is None:
            continue
        if isinstance(step, RetrieveClassificationStep) and step.evidence_for is not None:
            question = workflow.steps[step.evidence_for].condition
        elif isinstance(step, PruneStep):
            if question != step.condition:
                discovery = None
            continue
        elif isinstance(step, ConfirmStep):
            if step.condition != question or any(source.producer for source in retrieval_sources(step)):
                continue
        else:
            continue
        if index < previous_count or not isinstance(question, ComparisonPredicate) or question.operator != "=":
            continue
        refs = tuple(iter_semantic_references(question))
        if len(refs) != 1 or refs[0].semantic_type != "classification" or refs[0].field_path != "best.taxon" or refs[0].producer not in (None, "headline"):
            continue
        plans = []
        for plan in steps[index].endpoint_plans:
            roots = tuple(EndpointPlanRef(step_index=discovery, plan_index=position)
                          for position, root in enumerate(steps[discovery].endpoint_plans)
                          if (root.broker, root.origin) == (plan.broker, plan.origin)
                          and root.required and root.candidate_input_from_plan is None
                          and root.execution_reuse_from is None)
            if (roots and refs[0].channel in (None, plan.broker)
                    and plan.candidate_input_from is not None and plan.execution_reuse_from is None):
                plan = plan.model_copy(update={"discovery_evidence_from": roots})
                if (isinstance(step, RetrieveClassificationStep) and step.evidence_for == discovery
                        and discovery >= previous_count):
                    # Discovery narrows the search. The required classification
                    # step verifies the whole headline condition, including rows
                    # whose projection omits the label used by the native filter.
                    native, _ = headline_search_predicate(
                        question, broker=plan.broker, origin=plan.origin, graph=graph,
                    )
                    if native is not None:
                        branches = discovery_predicate_variants(native)
                        owner = rewritten[discovery]
                        owner_plans = list(owner.endpoint_plans)
                        for reference in roots:
                            root = owner_plans[reference.plan_index]
                            realization = root.predicate_realization
                            if (realization is not None and realization.residual == realization.pushdown
                                    and realization.residual in branches):
                                owner_plans[reference.plan_index] = root.model_copy(update={
                                    "predicate_realization": realization.model_copy(update={"residual": None}),
                                })
                        rewritten[discovery] = owner.model_copy(update={"endpoint_plans": tuple(owner_plans)})
            plans.append(plan)
        rewritten[index] = steps[index].model_copy(update={"endpoint_plans": tuple(plans)})
    return tuple(rewritten)


def _same_forced_retrieval_input(
    owner_step: RetrieveForcedPhotometryStep,
    owner_plan: EndpointPlan,
    lightcurve_step: RetrieveLightcurveStep | RetrieveMeasurementStep,
    supplement_plan: EndpointPlan,
) -> bool:
    if (
        owner_plan.request_params != supplement_plan.request_params
        or owner_plan.parameter_sources != supplement_plan.parameter_sources
        or owner_plan.predicate_realization != supplement_plan.predicate_realization
        or owner_plan.candidate_input_from_plan is not None
        or supplement_plan.candidate_input_from_plan is not None
    ):
        return False
    if owner_step.bands != getattr(lightcurve_step, "bands", None):
        return False
    if endpoint_time_context(owner_step) != endpoint_time_context(lightcurve_step):
        return False

    owner_target = owner_step.target
    lightcurve_target = lightcurve_step.target
    if owner_target is not None or lightcurve_target is not None:
        return (
            owner_target is not None
            and lightcurve_target is not None
            and owner_target == lightcurve_target
        )

    return (
        owner_plan.candidate_input_from is not None
        and supplement_plan.candidate_input_from is not None
        and owner_plan.candidate_input_from == supplement_plan.candidate_input_from
    )


def _mark_equivalent_retrieval_reuse(
    workflow: WorkflowIR,
    planned_steps: tuple[StepRun, ...],
) -> tuple[StepRun, ...]:
    rewritten = list(planned_steps)
    # A new component request may add required calls without repeating an earlier
    # required call with identical inputs. Never borrow a formerly optional call.
    for index, step in enumerate(workflow.steps):
        if not isinstance(step, EnrichStep):
            continue
        can_reuse_product = workflow.dsl_version >= CLAUSE_CONDITION_VERSION
        if not step.required_components and not can_reuse_product:
            continue
        plans = list(rewritten[index].endpoint_plans)
        for position, plan in enumerate(plans):
            if plan.execution_reuse_from is not None:
                continue
            for owner_index in range(index - 1, -1, -1):
                owner_step = workflow.steps[owner_index]
                if not isinstance(owner_step, EnrichStep):
                    continue
                same_product = (type(owner_step) is type(step)
                                and owner_step.model_dump(exclude={"required_components"})
                                == step.model_dump(exclude={"required_components"}))
                same_targets_only = (
                    can_reuse_product and owner_step.evidence_for is None and bool(plan.parameter_sources)
                    and all(path in (("target", "ids"), "target_id") for path in plan.parameter_sources.values())
                )
                if not same_product and not same_targets_only:
                    continue
                for owner_position, owner in enumerate(rewritten[owner_index].endpoint_plans):
                    same_target = (step.target is not None and step.target == owner_step.target)
                    same_candidates = (step.target is None and owner_step.target is None
                                       and plan.candidate_input_from is not None
                                       and plan.candidate_input_from == owner.candidate_input_from)
                    if (owner.required and (same_target or same_candidates)
                        and (plan.broker, plan.origin, plan.endpoint) == (owner.broker, owner.origin, owner.endpoint)
                        and plan.request_params == owner.request_params
                        and plan.parameter_sources == owner.parameter_sources
                        and plan.predicate_realization == owner.predicate_realization
                        and plan.candidate_input_from_plan is None and owner.candidate_input_from_plan is None):
                        plans[position] = plan.model_copy(update={
                            "execution_reuse_from": EndpointPlanRef(step_index=owner_index, plan_index=owner_position),
                            "candidate_input_from": None,
                        })
                        break
                if plans[position].execution_reuse_from is not None:
                    break
        rewritten[index] = rewritten[index].model_copy(update={"endpoint_plans": tuple(plans)})
    for step_index, step in enumerate(workflow.steps):
        if not isinstance(step, (RetrieveLightcurveStep, RetrieveMeasurementStep)):
            continue

        current_run = rewritten[step_index]
        current_plans = list(current_run.endpoint_plans)
        for plan_index, plan in enumerate(current_plans):
            if plan.execution_reuse_from is not None:
                continue
            owner_reference: EndpointPlanRef | None = None
            for owner_step_index in range(step_index - 1, -1, -1):
                owner_step = workflow.steps[owner_step_index]
                if not isinstance(owner_step, RetrieveForcedPhotometryStep):
                    continue
                owner_run = rewritten[owner_step_index]
                for owner_plan_index, owner_plan in enumerate(owner_run.endpoint_plans):
                    if (
                        owner_plan.broker,
                        owner_plan.origin,
                        owner_plan.endpoint,
                    ) != (plan.broker, plan.origin, plan.endpoint):
                        continue
                    if not _same_forced_retrieval_input(
                        owner_step,
                        owner_plan,
                        step,
                        plan,
                    ):
                        continue
                    owner_reference = EndpointPlanRef(
                        step_index=owner_step_index,
                        plan_index=owner_plan_index,
                    )
                    break
                if owner_reference is not None:
                    break

            if owner_reference is not None:
                current_plans[plan_index] = plan.model_copy(
                    update={
                        "execution_reuse_from": owner_reference,
                        "candidate_input_from": None,
                    }
                )

        rewritten[step_index] = current_run.model_copy(
            update={"endpoint_plans": tuple(current_plans)}
        )

    return tuple(rewritten)


def _classification_material_plans(
    step: RetrieveClassificationStep, workflow: WorkflowIR,
    earlier: list[StepRun], graph: CapabilityGraph,
) -> tuple[EndpointPlan, ...] | None:
    """Resolve a dynamic selector from an actual earlier discovery execution.

    This does not activate a search endpoint as a fresh retrieval recipe. The
    returned material plans must be marked as reuse by the same execution proof
    used for all other Gets below.
    """
    capabilities = classification_material_capabilities(
        step, tuple(workflow.steps[:len(earlier)]), graph,
    )
    if not capabilities:
        return None
    plans = []
    for capability in capabilities:
        owner = workflow.steps[capability.owner_index]
        matches = []
        for owner_plan in earlier[capability.owner_index].endpoint_plans:
            if not owner_plan.required or owner_plan.candidate_input_from_plan is not None:
                continue
            if (owner_plan.broker, owner_plan.origin, owner_plan.endpoint) != (
                capability.endpoint.broker, capability.endpoint.origin, capability.endpoint.endpoint,
            ):
                continue
            if not set(capability.record_types).intersection(_candidate_record_types(owner, owner_plan, graph)):
                continue
            material_plan = EndpointPlan(
                broker=owner_plan.broker, origin=owner_plan.origin,
                endpoint=owner_plan.endpoint,
                request_params=owner_plan.request_params,
            )
            if _candidate_execution_guarantees(owner, owner_plan, step, material_plan, graph,
                                               consumer_index=len(earlier)):
                matches.append(material_plan)
        if len(matches) != 1:
            return None
        plans.extend(matches)
    return tuple(plans)


def _counterpart_plans(step, graph):
    """Reuse declared cone/lookup recipes; never infer an object position from epochs."""
    from alertissimo.orchestration.matching.match import _counterpart_cone
    source = retrieval_sources(step)[0]
    pair = f"{source.broker}/{source.origin}"

    def provides_position(plan):
        endpoint = _capability_for_plan(graph, plan)
        projection = plan.request_params.get(endpoint.projection_param) if endpoint.supports_projection else None
        columns = ({column.strip().split(".")[-1] for column in projection.split(",")}
                   if isinstance(projection, str) else None)
        fields = {field.relative_field_path for field in graph.fields_for_endpoint(
            plan.broker, plan.origin, plan.endpoint)
            if field.semantic_record_type == f"summary@{plan.origin}:{plan.broker}"
            and (columns is None or field.raw_field in columns)}
        # A position basis marks coordinates taken from a representative detection.
        return (
            {"position.ra", "position.dec"} <= fields
            and "provenance.position_basis" not in fields
        )

    try:
        plans = list(plan_step(_counterpart_cone(step), graph))
        roots = {(plan.broker, plan.origin): index for index, plan in enumerate(plans)
                 if plan.candidate_input_from_plan is None}
        for (broker, origin), root_index in roots.items():
            if any((plan.broker, plan.origin) == (broker, origin) and provides_position(plan) for plan in plans):
                continue
            lookup = RetrievePopulationStep(sources=[Source(broker=broker, origin=origin)],
                target=TargetSelector(kind="object", ids=["0"]))
            supplements = list(plan_step(lookup, graph, plan_offset=len(plans)))
            if not any(provides_position(plan) for plan in supplements):
                raise PlanningDeferredError("no declared object-level summary position; measurement positions cannot substitute")
            supplements[0] = supplements[0].model_copy(update={
                "candidate_input_from_plan": PlanCandidateInputRef(plan_index=root_index),
            })
            plans.extend(supplements)
        return tuple(plan.model_copy(update={"required": True}) if provides_position(plan) else plan
                     for plan in plans)
    except PlanningError as error:
        raise PlanningDeferredError(f"counterpart {pair}: {error}") from error


def _plan_workflow_step(
    step: Step, graph: CapabilityGraph, workflow: WorkflowIR, earlier: list[StepRun], *, routes=(),
) -> tuple[EndpointPlan, ...]:
    """Plan one workflow occurrence, admitting orchestrated local steps."""

    if isinstance(step, RecencyStep) or len(earlier) in workflow.counterpart_populations():
        return ()

    if (is_search(step) and step.where is None and step.recency is None
        and not any(isinstance(item, MonitorStep) and item.mode == "batch" for item in workflow.steps)):
        raise PlanningDeferredError("an unbounded population requires latest, monitor batch, or match")
    if isinstance(step, MatchStep):
        from alertissimo.orchestration.matching.match import UnsupportedMatchError, _position_match_contract
        from alertissimo.orchestration.matching.skymap import sky_probe, sky_probe_plans

        try:
            if probe := sky_probe(step):
                if len(workflow.match_probe_indices(len(earlier))) > 1:
                    raise PlanningDeferredError("sky-map discovery needs a bounded event set")
                return sky_probe_plans(step, probe, graph)
            if not step.pairwise or retrieval_sources(step):
                _position_match_contract(step)
        except UnsupportedMatchError as error:
            raise PlanningDeferredError(str(error)) from error
        if step.pairwise and len(workflow.match_probe_indices(len(earlier))) > 1:
            raise PlanningDeferredError("match requires at least one bounded population")
        if retrieval_sources(step):
            if workflow.dsl_version < 12:
                raise PlanningDeferredError("external counterpart acquisition requires version 12; recompile from its DSL text")
            return _counterpart_plans(step, graph)
        return ()
    if (isinstance(step, ExportStep) or isinstance(step, PruneStep) and step.native_query is None
        or isinstance(step, NotifyStep) and step.channel == "email" and step.message is None):
        return ()
    candidates = initial_discovery_steps(workflow, graph) if not earlier else None
    if candidates is not None:
        plans = []
        for candidate in candidates:
            plans.extend(plan_step(candidate, graph, plan_offset=len(plans)))
        return tuple(plans)
    if routes:
        supported = tuple(item for _, item in routes if item.status == "supported")
        errors = tuple(item for _, item in routes if item.status != "supported"
                       and not alternative_discovery_sources(item, supported))
        if errors:
            status = "unsupported" if any(item.status == "unsupported" for item in errors) else "deferred"
            validation = CapabilityValidationResult(step.op, step.semantic_type, status, errors,
                "; ".join(f"{_source_text(item.source)}: {item.reason}" for item in errors))
            if status == "unsupported":
                raise _unsupported(validation)
            raise PlanningDeferredError(validation.reason)
        plans = []
        for candidate, item in routes:
            if item.status == "supported":
                plans.extend(plan_step(candidate, graph, plan_offset=len(plans)))
        return tuple(plans)
    if isinstance(step, EnrichStep):
        material = event_material_capabilities(step, tuple(workflow.steps[:len(earlier)]), graph)
        if material:
            plans = []
            for item in material:
                owners = earlier[item.owner_index].endpoint_plans
                matches = [
                    (index, plan) for index, plan in enumerate(owners)
                    if plan.required and plan.candidate_input_from_plan is None
                    and (plan.broker, plan.origin, plan.endpoint)
                    == (item.endpoint.broker, item.endpoint.origin, item.endpoint.endpoint)
                ]
                if len(matches) != 1:
                    raise PlanningDeferredError("event fetch needs a unique required population call")
                index, owner = matches[0]
                plans.append(EndpointPlan(
                    broker=owner.broker, origin=owner.origin, endpoint=owner.endpoint,
                    execution_reuse_from=EndpointPlanRef(step_index=item.owner_index, plan_index=index),
                ))
            return (*plans, *_native_filter_plans(step, graph))

    # Prefer proven, already-required discovery material even when a fresh
    # probabilities retrieval can now realize the selector locally.
    if isinstance(step, RetrieveClassificationStep):
        material = _classification_material_plans(step, workflow, earlier, graph)
        if material is not None:
            return (*material, *_native_filter_plans(step, graph))
    return plan_step(step, graph)


def _estimate_calls(workflow, steps, graph, policy, *, previous_run=None):
    """Conservative bound-call estimates; unknown populations remain unknown."""
    from alertissimo.orchestration.runtime.runner import _is_evidence_plan

    endpoints = {(item.broker, item.origin, item.endpoint): item for item in graph.endpoint_capabilities}
    initial = workflow.steps[0] if workflow.steps else None
    walk_enabled = (workflow.dsl_version >= 10 and is_search(initial) and initial.native_query is None
                    and initial.recency is not None and bool(steps[0].endpoint_plans)
                    and all(plan.candidate_input_from_plan is None and plan.execution_reuse_from is None
                        and (binding := graph.latest_selection_for(plan.broker, plan.origin, plan.endpoint)) is not None
                        and binding.order == "newest_first" for plan in steps[0].endpoint_plans))
    reports = {}
    population = {}
    has_evidence = False
    for step_run in steps:
        step = workflow.steps[step_run.step_index]
        if isinstance(step, RetrievePopulationStep):
            for plan in step_run.endpoint_plans:
                population[plan.origin] = len(step.target.ids) if is_lookup(step) else None
        for plan in step_run.endpoint_plans:
            key = f"{plan.origin}/{plan.broker}"
            report = reports.setdefault(key, {
                "origin": plan.origin, "broker": plan.broker,
                "discovery_calls": 0, "discovery_page_cap": policy.max_auto_pages,
                "evidence_calls_worst_case": 0, "evidence_calls_batched": 0,
                # Only explicit route claims activate the newest-first walk.
                "newest_first_walk": walk_enabled,
            })
            if plan.execution_reuse_from is not None:
                continue
            endpoint = endpoints[(plan.broker, plan.origin, plan.endpoint)]
            target = getattr(step, "target", None)
            bound = len(target.ids) if target is not None else population.get(plan.origin)
            if isinstance(step, MatchStep) and retrieval_sources(step):
                counts = [population.get(origin) for origin in step._candidate_origins]
                bound = (sum(counts) if all(count is not None for count in counts)
                         and plan.candidate_input_from_plan is None else None)
            batch = "target_id" in endpoint.collection_binding_roles
            target_bound = (plan.candidate_input_from is not None
                            or plan.candidate_input_from_plan is not None
                            or target is not None)
            calls = (0 if bound == 0 else 1) if batch or not target_bound else bound
            if isinstance(step, MatchStep) and plan.candidate_input_from_plan is not None:
                # A cone can return multiple objects per candidate. Their lookup
                # batch count is unknown until its receipt is normalized.
                calls = None
            if walk_enabled and target_bound:
                # Ordered candidates can require separate batches. Unknown
                # population cannot be advertised as one worst-case invocation.
                calls = bound
            if isinstance(step, RetrievePopulationStep) and step.entity == "event":
                pins = any(plan.request_params.get(name) for name in ("map_versions", "map_times"))
                calls = calls * 4 if is_lookup(step) and calls is not None and not pins else None
            if _is_evidence_plan(step, plan):
                has_evidence = True
                previous = report["evidence_calls_worst_case"]
                report["evidence_calls_worst_case"] = (
                    None if previous is None or calls is None else previous + calls
                )
                if batch:
                    previous_batched = report["evidence_calls_batched"]
                    report["evidence_calls_batched"] = (None if previous_batched is None or calls is None
                                                        else previous_batched + calls)
            elif isinstance(step, RetrievePopulationStep):
                report["discovery_calls"] += calls
    estimates = [item["evidence_calls_worst_case"] for item in reports.values()]
    unknown = any(value is None for value in estimates)
    total = None if unknown else sum(estimates)
    warnings = ()
    if has_evidence and (unknown or total > policy.evidence_soft_calls):
        warnings = (
            "evidence_budget_soft: worst-case evidence calls "
            f"{'are unknown' if unknown else total}; evidence_soft_calls={policy.evidence_soft_calls}; "
            "narrow your search if this cost is too high. "
            f"Runtime evidence_max_calls={policy.evidence_max_calls} remains enforced.",
        )
    for step in workflow.steps:
        if (is_search(step) and step.recency is not None
            and step.recency.after is not None
            and isinstance(workflow.steps[step.recency.after], ConfirmStep)):
            warnings += (
                (f"confirmation_before_latest: ordered walk confirms examined candidates before latest {step.recency.count}; "
                 f"evidence_latest_walk_max_calls={policy.evidence_latest_walk_max_calls}." if walk_enabled else
                 "confirmation_before_latest: confirmation costs cover the full initial population "
                 f"before latest {step.recency.count}, under evidence_max_calls={policy.evidence_max_calls}; "
                 "no newest-first walk is active."),
            )
    from alertissimo.data_layer.runtime.classification_headline import headline_reference, load_policy
    from alertissimo.data_layer.paths import PROVIDERS_ROOT
    previous_count = len(previous_run.workflow.steps) if previous_run is not None else 0
    if previous_run is not None:
        warnings += tuple(warning for warning in previous_run.plan_warnings
                          if warning.startswith("headline_unknown:"))
    candidate_pairs, classification_pairs, warned = set(), set(), set()
    fresh_pairs = set()
    for index, step in enumerate(workflow.steps):
        pairs = {(source.broker, source.origin) for source in retrieval_sources(step)
                 if source.broker is not None and source.origin is not None}
        if isinstance(step, RetrievePopulationStep):
            candidate_pairs = pairs
            classification_pairs = set()
            fresh_pairs = set()
        if isinstance(step, RetrieveClassificationStep):
            classification_pairs.update(pairs)
        if index < previous_count:
            continue
        if isinstance(step, (RetrievePopulationStep, RetrieveClassificationStep, ConfirmStep)):
            fresh_pairs.update(pairs)
        for reference in iter_semantic_references(step.condition):
            if not headline_reference(reference) or reference.field_path != "best.taxon":
                continue
            targets = pairs if pairs else candidate_pairs | classification_pairs
            for broker, origin in sorted(targets):
                pair = (broker, origin)
                # Local continuation consumes pinned material, not today's policy.
                # Only new acquisitions/assessments may inspect the current inventory.
                if (pair not in fresh_pairs or pair in warned or reference.channel not in (None, broker)
                    or not (PROVIDERS_ROOT / broker / origin / "classifiers.yaml").is_file()):
                    continue
                if not load_policy(broker, origin)["headline"]:
                    warned.add(pair)
                    warning = (f"headline_unknown: {broker}/{origin} has no headline classifiers; "
                               "classification.best.taxon is always unknown there.")
                    if warning not in warnings:
                        warnings += (warning,)
    return reports, warnings


def validate_batch_monitor(step: MonitorStep, policy: ExecutionPolicy, watched_count: int) -> None:
    minimum = policy.monitor_min_batch_seconds
    if step.interval.total_seconds() < minimum:
        raise PlanningError(f"monitor batch interval must be at least {minimum} seconds")
    maximum = policy.monitor_max_watched_objects
    if watched_count > maximum:
        raise PlanningError(f"monitor supports at most {maximum} watched objects; narrow your search")


def _check_delivery_execution(
    workflow: WorkflowIR, policy: ExecutionPolicy | None, *, continuation: bool,
) -> None:
    if workflow.dsl_version < DELIVERY_LANGUAGE_VERSION:
        return
    reasons = []
    monitor_mode = None
    initial = next(iter(workflow.steps), None)
    topic = (is_search(initial) and initial.native_query is not None
             and initial.native_query.form == "topic")
    for step in workflow.steps:
        if isinstance(step, MonitorStep) and step.mode is not None:
            monitor_mode = step.mode
            if monitor_mode == "batch":
                policy = policy or load_execution_policy()
                watched = len(initial.target.ids) if is_lookup(initial) and not continuation else 0
                validate_batch_monitor(step, policy, watched)
            elif not topic:
                reasons.append("monitor live requires where topic")
        elif isinstance(step, NotifyStep) and (step.channel != "email" or step.message is not None):
            reasons.append(f"{step.channel} notification execution is pending")
    if topic and monitor_mode is None:
        reasons.append("where topic requires monitor batch or monitor live")
    if reasons:
        raise PendingExecutionError("not runnable yet: " + "; ".join(dict.fromkeys(reasons)))
    if monitor_mode:
        raise BatchRunnerRequiredError(f"monitor {monitor_mode} requires monitor_dsl with a local state path")



def _topic_lookup_plan(step: Step) -> tuple[EndpointPlan, ...]:
    if not is_lookup(step) or step.target.kind != "object" or len(retrieval_sources(step)) != 1:
        return ()
    source = retrieval_sources(step)[0]
    if source.broker != "lasair" or source.origin not in {"ztf", "lsst"}:
        return ()
    return (EndpointPlan(
        broker=source.broker, origin=source.origin, endpoint="query", semantic_type="summary",
        parameter_sources={"conditions": ("target", "ids")},
        request_params={"selected": lasair_summary_columns(source.origin), "tables": "objects",
                        "limit": 1000, "offset": 0},
    ),)


def _attach_event_map_requests(workflow, steps, graph, previous_count):
    """Send only map pins actually consumed by matches in this workflow."""
    from alertissimo.orchestration.ir.operations import SkyMap
    from alertissimo.orchestration.ir.predicates import SpatialRelation, predicate_children

    def regions(predicate):
        if isinstance(predicate, SpatialRelation) and isinstance(predicate.region, SkyMap):
            yield predicate.region
        for child in predicate_children(predicate):
            yield from regions(child)

    pins = {}
    for step in workflow.steps:
        if isinstance(step, MatchStep) and step.pairwise:
            for region in regions(step.where):
                pins.setdefault(region.of.set, []).append(region)
    planned = []
    for index, owner in enumerate(steps):
        step = workflow.steps[index]
        if index < previous_count or not isinstance(step, RetrievePopulationStep):
            planned.append(owner)
            continue
        regions_for_set = pins.get(step.name, ())
        versions = list(dict.fromkeys(region.version for region in regions_for_set if region.version))
        times = list(dict.fromkeys(region.as_of.isoformat() for region in regions_for_set if region.as_of))
        plans = []
        for plan in owner.endpoint_plans:
            endpoint = _capability_for_plan(graph, plan)
            values = {
                "map_versions": versions,
                "map_times": times,
                "latest_count": step.recency.count if step.recency and step.condition is None else None,
            }
            supplied = {key: value for key, value in values.items() if key in endpoint.params and value}
            plans.append(plan.model_copy(update={"request_params": {**plan.request_params, **supplied}}) if supplied else plan)
        planned.append(owner.model_copy(update={"endpoint_plans": tuple(plans)}))
    return tuple(planned)


def plan_workflow(
    workflow: WorkflowIR, graph: CapabilityGraph, *, policy: ExecutionPolicy | None = None,
    previous_run: WorkflowRun | None = None, topic_lookup: bool = False,
) -> WorkflowRun:
    """Plan Steps, then mark candidate dependencies and proven execution reuse."""

    previous_count = len(previous_run.workflow.steps) if previous_run is not None else 0
    if previous_run is not None and (reason := previous_run.workflow.continuation_refusal()):
        raise PlanningError(reason)
    if previous_run is not None and workflow.steps[:previous_count] != previous_run.workflow.steps:
        raise PlanningError("continuation changes the previously executed semantic workflow prefix")
    _check_delivery_execution(workflow, policy, continuation=previous_run is not None)
    if previous_run is not None and workflow.dsl_version != previous_run.workflow.dsl_version:
        if not previous_run.workflow.dsl_version < workflow.dsl_version == VALUE_QUANTIFICATION_VERSION:
            raise PlanningError("continuation changes the previously executed semantic workflow prefix")
        # The v44 count mode is stored on each operand. The prefix equality
        # above and the incremental physical-plan checks keep earlier intent pinned.
    voice_issues = confirmation_voice_issues(workflow, graph, start_index=previous_count)
    if voice_issues:
        index, reason = voice_issues[0]
        raise _unsupported(CapabilityValidationResult("confirm", None, "unsupported", (), f"step_index {index}: {reason}"))
    issues = collection_workflow_issues(workflow, graph)
    if issues:
        index, reason = issues[0]
        raise PlanningDeferredError(f"step_index {index}: {reason}")
    pending_run = WorkflowRun.from_workflow(workflow)
    earlier: list[StepRun] = []
    discovery_notes = []
    counterparts = workflow.counterpart_populations()
    for step_run in pending_run.steps:
        step = pending_run.step_at(step_run.step_index)
        routes = (population_routes(workflow, step_run.step_index, graph)
                  if isinstance(step, RetrievePopulationStep) and step_run.step_index not in counterparts else ())
        supported = tuple(item for _, item in routes if item.status == "supported")
        notes = tuple(population_route_note(item, peers, step)
                      for _, item in routes if item.status != "supported"
                      and (peers := alternative_discovery_sources(item, supported)))
        discovery_notes.extend(notes)
        if (previous_run is not None and step_run.step_index < previous_count
            and isinstance(step, ConfirmStep) and any(source.producer is not None for source in retrieval_sources(step))
            and previous_run.steps[step_run.step_index].state == StepRunState.SUCCEEDED):
            # A completed producer assessment is pinned, like its prior material.
            # Reuse only this new kind of Confirm; existing continuation planning
            # and its physical-prefix checks remain unchanged for other Steps.
            endpoint_plans = previous_run.steps[step_run.step_index].endpoint_plans
        else:
            grouped = _topic_lookup_plan(step) if not earlier and (topic_lookup or previous_count) else ()
            if grouped and (topic_lookup or previous_run.steps[0].endpoint_plans == grouped):
                endpoint_plans = grouped
            else:
                endpoint_plans = _plan_workflow_step(step, graph, workflow, earlier, routes=routes)
            if previous_run is not None and step_run.step_index < previous_count and is_cone(step):
                recorded = previous_run.steps[step_run.step_index].endpoint_plans
                additions = endpoint_plans[len(recorded):]
                # New optional positional evidence cannot alter a completed cone's
                # physical prefix. Replay can derive only from its captured records.
                if recorded and additions and endpoint_plans[:len(recorded)] == recorded and all(
                    not plan.required and plan.candidate_input_from_plan is not None for plan in additions
                ):
                    endpoint_plans = recorded
        earlier.append(StepRun(
            step_index=step_run.step_index, state=StepRunState.PLANNED,
            endpoint_plans=endpoint_plans, warnings=notes,
        ))
    planned_steps = _mark_candidate_dependencies(workflow, tuple(earlier), graph)
    planned_steps = _mark_equivalent_retrieval_reuse(workflow, planned_steps)
    planned_steps = _mark_discovery_evidence(workflow, planned_steps, graph, previous_count=previous_count)
    if previous_run is not None:
        prefix = []
        for index, owner in enumerate(planned_steps[:previous_count]):
            prior_plans = previous_run.steps[index].endpoint_plans
            plans = list(owner.endpoint_plans)
            verifies_later = is_search(workflow.steps[index]) and workflow.population_evidence_end(index) > index
            for position, (plan, recorded) in enumerate(zip(plans, prior_plans)):
                updates = {"discovery_evidence_from": recorded.discovery_evidence_from}
                realization = plan.predicate_realization
                # Keep a completed headline search's recorded placement of verification.
                if (verifies_later and realization is not None and realization.residual == realization.pushdown
                        and recorded.predicate_realization == realization.model_copy(update={"residual": None})):
                    updates["predicate_realization"] = recorded.predicate_realization
                plans[position] = plan.model_copy(update=updates)
            prefix.append(owner.model_copy(update={"endpoint_plans": tuple(plans)}))
        planned_steps = (*prefix, *planned_steps[previous_count:])
    planned_steps = _attach_event_map_requests(workflow, planned_steps, graph, previous_count)
    expected_calls, plan_warnings = _estimate_calls(
        workflow, planned_steps, graph, policy or load_execution_policy(),
        previous_run=previous_run,
    )
    return WorkflowRun(workflow=workflow, steps=planned_steps,
                       expected_calls=expected_calls, plan_warnings=tuple(dict.fromkeys((*plan_warnings, *discovery_notes))))


__all__ = [
    "PlanningError",
    "PlanningAmbiguityError",
    "UnsupportedStepError",
    "PlanningDeferredError",
    "PlanningNotApplicableError",
    "plan_step",
    "plan_workflow",
]
