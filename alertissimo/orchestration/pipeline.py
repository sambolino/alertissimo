"""High-level staged orchestration for runtime workflow dependencies.

The lower-level planner, binder, executor, and normalizer remain independently
usable. This driver composes them when later physical calls need semantic values
that only exist after an earlier Step has executed and normalized.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_search, is_lookup, endpoint_time_context, retrieval_sources

from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Protocol

from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.execution.executor import (
    EndpointPaginationError, ExecutionPolicyLimitError, RegistryEndpointExecutor,
)
from alertissimo.data_layer.execution.policy import load_execution_policy
from alertissimo.orchestration.derivation.derive import apply_cone_separation
from alertissimo.orchestration.runtime.runner import _is_evidence_plan, _execute_evidence_call
from alertissimo.data_layer.transforms.temporal import utc_instant
from alertissimo.data_layer.representations import Portfolio
from alertissimo.orchestration.binding import bind_endpoint_calls
from alertissimo.orchestration.binding.models import StepBindingResult
from alertissimo.orchestration.normalization.selection import (
    active_step_execution, apply_deferred_search_selection, validate_time_selection_payloads, validate_latest_selection_payloads,
)
from alertissimo.orchestration.normalization.normalize import (
    _component_empty_evidence, _detection_collection_evidence, filter_execution_groups,
    _initial_evidence_availability, _prune_unavailable_evidence, _record_execution_ids,
    _retrieval_positions,
    apply_folded_native_filters, filter_material_view, native_filter_view, split_native_filter_results,
    summary_completion_execution_ids, summary_completion_ids,
)
from alertissimo.orchestration.confirmation.confirm import (
    confirm_step_portfolios, discovery_evidence, prior_confirmation_evidence,
)
from alertissimo.orchestration.ir.steps import (
    ConfirmStep,
    DeriveStep,
    PruneStep,
    RecencyStep,
    EnrichStep,
    MatchStep,
    DeriveLightcurveStep,
)
from alertissimo.orchestration.ir.predicates import contains_collection_predicate
from alertissimo.orchestration.matching import match_step_portfolios
from alertissimo.orchestration.normalization import (
    ExecutionPortfolioResult,
    StepPortfolioResult,
    WorkflowPortfolioResult,
    consolidate_portfolios,
    normalize_execution,
    apply_classification_selection,
    normalize_workflow_execution,
    prune_portfolios,
    summary_object_identity,
    apply_search_selection,
    apply_time_selection,
)
from alertissimo.orchestration.runtime import (
    StepExecutionResult,
    StepRun,
    StepRunState,
    WorkflowExecutionError,
    WorkflowExecutionResult,
    WorkflowRun,
    execute_bound_call,
)


class EndpointExecutor(Protocol):
    def execute(self, broker: str, origin: str, endpoint: str, params=None, headers=None) -> ExecutionResult: ...


class CandidateFlowError(ValueError):
    """Runtime candidate output cannot safely supply a dependent endpoint call."""


@dataclass(frozen=True)
class StagedWorkflowResult:
    """One fully executed staged workflow plus its occurrence-aligned products."""

    execution: WorkflowExecutionResult
    bindings: tuple[StepBindingResult, ...]
    normalized: WorkflowPortfolioResult

    @property
    def run(self) -> WorkflowRun:
        return self.execution.run


def _updated_run(run: WorkflowRun, step: StepRun) -> WorkflowRun:
    steps = list(run.steps)
    steps[step.step_index] = step
    return run.model_copy(update={"steps": tuple(steps)})


def _error_description(error: Exception) -> str:
    detail = str(error).strip()
    return f"{type(error).__name__}: {detail}" if detail else type(error).__name__


def _supplementary_warning(step_index: int, plan_index: int, plan, error: Exception) -> str:
    return (
        f"supplementary endpoint plan failed (step_index {step_index}, "
        f"plan_index {plan_index}, {plan.broker}/{plan.origin}/{plan.endpoint}): "
        f"{_error_description(error)}"
    )


def _candidate_id(portfolio: Portfolio) -> str:
    values = {
        str(value)
        for record in portfolio.records
        if record.semantic_type.split("@", 1)[0] == "summary"
        for key, value in record.fields.items()
        if key == "identity.object_id" and value is not None
    }
    if len(values) != 1:
        raise CandidateFlowError(
            "candidate Portfolio must expose exactly one summary.identity.object_id; "
            f"found {sorted(values)!r}"
        )
    return next(iter(values))


def _candidate_origin(portfolio: Portfolio) -> str:
    origins = {execution.origin for execution in portfolio.executions}
    if len(origins) != 1:
        raise CandidateFlowError(
            "candidate Portfolio must retain exactly one execution origin; "
            f"found {sorted(origins)!r}"
        )
    return next(iter(origins))


def _execution_plan_indexes(
    step_run: StepRun, result: StepExecutionResult, *, checked_evidence: bool = False,
) -> tuple[int, ...]:
    if step_run.execution_plan_indexes:
        if len(step_run.execution_plan_indexes) != len(result.executions):
            raise CandidateFlowError(
                f"candidate source step_index {step_run.step_index} has sparse "
                "execution metadata that does not match its execution results"
            )
        return step_run.execution_plan_indexes
    if len(step_run.endpoint_plans) == len(result.executions):
        return tuple(range(len(result.executions)))
    if not result.executions and (checked_evidence or all(
        index in step_run.vacuous_plan_indexes
        or plan.discovery_evidence_from and any(warning.startswith("evidence_topup_budget:") for warning in step_run.warnings)
        for index, plan in enumerate(step_run.endpoint_plans)
    )):
        return ()
    raise CandidateFlowError(
        f"candidate source step_index {step_run.step_index} is not execution-aligned"
    )


def _candidate_view_from_step(
    step_run: StepRun,
    result: StepExecutionResult,
    *,
    material_source: StepPortfolioResult | None = None,
    normalized_execution_cache: dict[str, tuple[Portfolio, ...]],
    validate_semantic_model: bool,
    checked_evidence: bool = False,
    graph=None,
    diagnostics: list[str] | None = None,
) -> StepPortfolioResult:
    """Build the semantic candidate/material view needed during staged execution."""

    step_run, result = active_step_execution(step_run, result)
    plan_indexes = _execution_plan_indexes(step_run, result, checked_evidence=checked_evidence)
    validate_time_selection_payloads(step_run, result, graph=graph)
    validate_latest_selection_payloads(step_run, result, graph=graph)
    executions: list[ExecutionPortfolioResult] = []
    for plan_index, execution in zip(plan_indexes, result.executions):
        plan = step_run.endpoint_plans[plan_index]
        execution_id = execution.internal_execution_id.value
        portfolios = normalized_execution_cache.get(execution_id)
        if portfolios is None:
            portfolios = normalize_execution(
                execution,
                validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
            )
            normalized_execution_cache[execution_id] = portfolios
        realization = plan.predicate_realization
        residual = realization.residual if realization is not None else None
        if residual is not None:
            portfolios = prune_portfolios(portfolios, residual, diagnostics=diagnostics)
        executions.append(
            ExecutionPortfolioResult(
                execution_id=execution_id,
                portfolios=portfolios,
            )
        )
    own = StepPortfolioResult(
        step_index=step_run.step_index,
        executions=tuple(executions),
    )
    if material_source is None:
        return own
    if material_source.pairs is not None:
        from alertissimo.orchestration.matching.pairs import enrich_pairs
        return enrich_pairs(material_source, own)
    if any(isinstance(path, tuple) and path[:1] == ("candidate",)
           for plan in step_run.endpoint_plans for path in (plan.parameter_sources or {}).values()):
        from alertissimo.orchestration.normalization.normalize import _materialize_enrichment_view
        return _materialize_enrichment_view(step_run, own, [], source=material_source,
                                            physical_executions=result.executions)
    # A targeted enrichment cannot expand the source population during staging,
    # even when a fresh physical response contains additional objects.
    survivors = {summary_object_identity(portfolio) for portfolio in material_source.portfolios} - {None}
    incoming = tuple(portfolio for portfolio in own.portfolios
                     if summary_object_identity(portfolio) in survivors)
    return StepPortfolioResult(
        step_index=step_run.step_index,
        executions=own.executions,
        materialized_portfolios=consolidate_portfolios(material_source.portfolios + incoming),
    )


def _candidate_ids_by_origin_from_view(
    view: StepPortfolioResult,
) -> dict[str, tuple[str, ...]]:
    ids_by_origin: dict[str, list[str]] = {}
    seen_by_origin: dict[str, set[str]] = {}
    for portfolio in view.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None:
            raise CandidateFlowError(
                "candidate Portfolio must expose one unambiguous summary object identity"
            )
        origin, candidate_id = identity
        seen = seen_by_origin.setdefault(origin, set())
        if candidate_id in seen:
            continue
        seen.add(candidate_id)
        ids_by_origin.setdefault(origin, []).append(candidate_id)
    return {origin: tuple(ids) for origin, ids in ids_by_origin.items()}


def _candidate_view_from_plan_executions(
    step_run: StepRun,
    plan_index: int,
    executions: tuple[ExecutionResult, ...],
    *,
    normalized_execution_cache: dict[str, tuple[Portfolio, ...]],
    validate_semantic_model: bool,
    diagnostics: list[str] | None = None,
) -> StepPortfolioResult:
    """Normalize one physical plan early for a same-Step dependent plan."""

    plan = step_run.endpoint_plans[plan_index]
    normalized: list[ExecutionPortfolioResult] = []
    for execution in executions:
        execution_id = execution.internal_execution_id.value
        portfolios = normalized_execution_cache.get(execution_id)
        if portfolios is None:
            portfolios = normalize_execution(
                execution,
                validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
            )
            normalized_execution_cache[execution_id] = portfolios
        realization = plan.predicate_realization
        residual = realization.residual if realization is not None else None
        if residual is not None:
            portfolios = prune_portfolios(portfolios, residual, diagnostics=diagnostics)
        normalized.append(
            ExecutionPortfolioResult(
                execution_id=execution_id,
                portfolios=portfolios,
            )
        )
    return StepPortfolioResult(
        step_index=step_run.step_index,
        executions=tuple(normalized),
    )


def _filter_view(
    step: PruneStep,
    step_index: int,
    source: StepPortfolioResult,
    *, diagnostics: list[str] | None = None,
    collection_evidence=None, graph=None, record_execution_ids=None, summary_evidence=frozenset(), reference_time=None,
    skymap_computations=None,
) -> StepPortfolioResult:
    if source.pairs is not None:
        from alertissimo.orchestration.matching.pairs import filter_pairs
        return filter_pairs(source, step_index, step.where, reference_time=reference_time,
                            diagnostics=diagnostics, graph=graph, collection_evidence=collection_evidence,
                            record_execution_ids=record_execution_ids, skymap_computations=skymap_computations)
    if step.condition is None:
        executions = source.executions
        materialized = source.portfolios
    else:
        materialized = prune_portfolios(source.portfolios, step.condition, diagnostics=diagnostics,
                                       collection_evidence=collection_evidence, graph=graph,
                                       record_execution_ids=record_execution_ids, summary_evidence=summary_evidence)
        executions = filter_execution_groups(source, step.condition, materialized)
    return StepPortfolioResult(
        step_index=step_index,
        executions=executions,
        materialized_portfolios=materialized,
    )


def _candidate_source_indices(run: WorkflowRun) -> frozenset[int]:
    indices = {
        reference.step_index
        for step_run in run.steps
        for plan in step_run.endpoint_plans
        for reference in [plan.candidate_input_from]
        if reference is not None
    }
    indices.update(
        step_run.candidate_input_from.step_index
        for step_run in run.steps
        if step_run.candidate_input_from is not None
    )
    indices.update(
        step_run.material_input_from.step_index
        for step_run in run.steps
        if step_run.material_input_from is not None
    )
    indices.update(index for index, step in enumerate(run.workflow.steps)
                   if isinstance(step, EnrichStep) and run.workflow.local_retrieval_condition(index) is not None)
    indices.update(owner for index, step in enumerate(run.workflow.steps)
                   if isinstance(step, MatchStep) and step.pairwise
                   for owner in run.workflow.match_input_indices(index))
    return frozenset(indices)



def _topic_lookup_calls(step, step_run, plan_index, registry, bound, executions, cache, warnings, *,
                           attempts, reference_time, validate_semantic_model):
    """Retry only missing summaries before downstream Steps see the population."""
    plan = step_run.endpoint_plans[plan_index]
    target = step.target
    for attempt in range(1, attempts + 1):
        yield from bound
        view = _candidate_view_from_plan_executions(
            step_run, plan_index, tuple(executions), normalized_execution_cache=cache,
            validate_semantic_model=validate_semantic_model, diagnostics=warnings,
        )
        found = set(_candidate_ids_by_origin_from_view(view).get(plan.origin, ()))
        missing = [oid for oid in target.ids if oid not in found]
        if not missing:
            return
        if attempt == attempts:
            warnings.append(f"topic_lookup_unavailable: Lasair/{plan.origin} skipped {len(missing)} objects "
                            f"after {attempts} lookup attempts; IDs include {missing[:5]!r}.")
            return
        remaining = step.model_copy(update={"target": target.model_copy(update={"ids": missing})})
        bound = bind_endpoint_calls(remaining, plan, registry, reference_time=reference_time)


def execute_staged_workflow_run(
    run: WorkflowRun,
    registry: EndpointRegistry,
    executor: EndpointExecutor,
    *,
    validate_semantic_model: bool = True,
    reference_time: datetime | None = None,
    _reference_times: dict[int, datetime] | None = None,
    _prior_steps: tuple[StepPortfolioResult, ...] = (),
    graph=None,
    _disable_walk=False,
    _walk_root=None,
    _evidence_budget=None,
    _preserved_execution=None,
    _identity_order=False,
    _topic_lookup_attempts=0,
) -> StagedWorkflowResult:
    """Bind and execute a planned workflow as runtime values become available.

    Filter and Match may expose local candidate views early when a downstream call
    depends on them. Confirm is hybrid: its registered provider calls execute first,
    their normalized evidence is evaluated by the distinct-broker quorum, and only
    Confirm survivors become runtime targets for later provider calls. Final
    occurrence-aligned semantic views remain owned by the normal finalization phase.
    """

    if any(step.state is not StepRunState.PLANNED for step in run.steps):
        raise CandidateFlowError("staged execution requires a fully planned WorkflowRun")
    if reference_time is not None:
        reference_time = utc_instant(reference_time)
    binds_extrema = any(isinstance(step, MatchStep) and step.binds_measurement_extremum
                        for step in run.workflow.steps)
    if graph is None and (binds_extrema or any((isinstance(step, EnrichStep) and step.required_components)
                          or contains_collection_predicate(step.condition) for step in run.workflow.steps)):
        from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
        graph = build_capability_graph(registry.root)

    if not _disable_walk and not _prior_steps and run.workflow.dsl_version >= 10:
        if graph is None and any(getattr(step, "recency", None) is not None for step in run.workflow.steps):
            from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
            graph = build_capability_graph(registry.root)
        if graph is not None and _walk_eligible(run, graph):
            return _execute_latest_walk(run, registry, executor, graph,
                validate_semantic_model=validate_semantic_model, reference_time=reference_time)
    from alertissimo.orchestration.matching.pairs import forced_measurement_payloads

    forced_payloads = forced_measurement_payloads(graph) if binds_extrema else frozenset()
    updated_run = run
    bindings: list[StepBindingResult] = []
    step_results: list[StepExecutionResult] = []
    execution_cache: dict[tuple[int, int], list[ExecutionResult]] = {}
    normalized_execution_cache: dict[str, tuple[Portfolio, ...]] = {}
    for prior in _prior_steps:
        for execution in prior.executions:
            normalized_execution_cache.setdefault(execution.execution_id, execution.portfolios)
    candidate_views_by_step: dict[int, StepPortfolioResult] = {}
    candidate_ids_by_origin_by_step: dict[int, dict[str, tuple[str, ...]]] = {}
    candidate_sources = _candidate_source_indices(run)
    policy = getattr(executor, "policy", None) or load_execution_policy()
    evidence_budget = (_evidence_budget if _evidence_budget is not None else
                       {"calls": 0, "limit": policy.evidence_max_calls, "source": policy.source_path})

    for original_step_run in run.steps:
        step_index = original_step_run.step_index
        step = run.step_at(step_index)
        if _preserved_execution is not None and step_index < len(_preserved_execution.run.steps):
            prior = _preserved_execution
            restored = prior.run.steps[step_index]
            updated_run = _updated_run(updated_run, restored)
            bindings.append(prior.bindings[step_index])
            step_results.append(prior.execution.steps[step_index])
            view = prior.normalized.steps[step_index]
            candidate_views_by_step[step_index] = view
            candidate_ids_by_origin_by_step[step_index] = _candidate_ids_by_origin_from_view(view)
            indexes = restored.execution_plan_indexes or tuple(range(len(prior.execution.steps[step_index].executions)))
            for index, execution in zip(indexes, prior.execution.steps[step_index].executions):
                if restored.latest_walk and execution.internal_execution_id.value in restored.latest_walk.discarded_execution_ids:
                    continue
                execution_cache.setdefault((step_index, index), []).append(execution)
            continue
        if step_index == 0 and _walk_root is not None:
            root_run, root_result, root_binding, root_view = _walk_root
            updated_run = _updated_run(updated_run, root_run)
            bindings.append(root_binding)
            step_results.append(root_result)
            candidate_views_by_step[0] = root_view
            candidate_ids_by_origin_by_step[0] = _candidate_ids_by_origin_from_view(root_view)
            indexes = root_run.execution_plan_indexes or tuple(range(len(root_result.executions)))
            for index, execution in zip(indexes, root_result.executions):
                execution_cache.setdefault((0, index), []).append(execution)
            continue
        step_reference = None
        pair_prune = (isinstance(step, PruneStep) and original_step_run.candidate_input_from is not None
                      and (source := candidate_views_by_step.get(original_step_run.candidate_input_from.step_index)) is not None
                      and source.pairs is not None)
        if endpoint_time_context(step) is not None or isinstance(step, MatchStep) and step.pairwise or pair_prune:
            step_reference = (_reference_times or {}).get(step_index, reference_time)
            if step_reference is None:
                step_reference = datetime.now(timezone.utc)

        if isinstance(step, RecencyStep) or step_index in run.workflow.counterpart_populations():
            reference = original_step_run.material_input_from
            if reference is None and step_index not in run.workflow.counterpart_populations():
                raise CandidateFlowError(f"{step.op} requires earlier material")
            source_view = candidate_views_by_step[reference.step_index] if reference is not None else None
            view = StepPortfolioResult(
                step_index=step_index, executions=(), materialized_portfolios=source_view.portfolios if source_view else (),
            )
            candidate_views_by_step[step_index] = view
            candidate_ids_by_origin_by_step[step_index] = _candidate_ids_by_origin_from_view(view)
            bindings.append(StepBindingResult(step_index=step_index, bound_calls=()))
            step_results.append(StepExecutionResult(step_index=step_index, executions=()))
            updated_run = _updated_run(updated_run, original_step_run.model_copy(update={"state": StepRunState.SUCCEEDED}))
            continue

        if isinstance(step, DeriveStep):
            from alertissimo.orchestration.derivation.derive import derivation_broker_order, derive_step_portfolios
            reference = original_step_run.material_input_from
            if reference is None or reference.step_index not in candidate_views_by_step:
                raise CandidateFlowError("derive requires earlier lightcurve material")
            view = (_prior_steps[step_index] if step_index < len(_prior_steps) else derive_step_portfolios(
                step, candidate_views_by_step[reference.step_index], step_index=step_index, reference_time=step_reference,
                broker_order=derivation_broker_order(run.workflow, step_index)))
            view = apply_deferred_search_selection(run.workflow, view, candidate_views_by_step, updated_run.steps)
            candidate_views_by_step[step_index] = view
            candidate_ids_by_origin_by_step[step_index] = _candidate_ids_by_origin_from_view(view)
            bindings.append(StepBindingResult(step_index=step_index, bound_calls=()))
            step_results.append(StepExecutionResult(step_index=step_index, executions=()))
            updated_run = _updated_run(updated_run, original_step_run.model_copy(
                update={"time_reference": step_reference},
            ))
            continue

        if isinstance(step, MatchStep) and retrieval_sources(step):
            # Acquisitions belong to this Match occurrence. Reuse cone planning,
            # binding, evidence accounting and normalizers; no hidden IR Step.
            from alertissimo.orchestration.matching.match import _groups, _counterpart_cone
            reference = original_step_run.candidate_input_from
            if reference is None or reference.step_index not in candidate_views_by_step:
                raise CandidateFlowError("external Match requires an earlier candidate/material view")
            source_view = candidate_views_by_step[reference.step_index]
            from alertissimo.orchestration.matching.skymap import sky_probe, sky_probe_inputs

            probe = sky_probe(step)
            skipped_limits = {}
            if probe is not None:
                positions = ()
            elif step.pairwise:
                from alertissimo.orchestration.matching.pairs import probe_positions
                positions = tuple(probe_positions(step, source_view, forced_payloads=forced_payloads,
                                                  skipped_limits=skipped_limits))
            else:
                positions = tuple((group.identity, group.position) for group in _groups(source_view)
                                  if group.identity[0] in step._candidate_origins)
            calls, call_indexes, executions, execution_indexes, vacuous = [], [], [], [], []
            warnings = list(original_step_run.warnings)
            skymap_computations = dict.fromkeys(original_step_run.skymap_computations)
            by_plan = {}
            try:
                discovered = {}
                if probe is not None:
                    event_owner = next(input_index for population_index, input_index in zip(
                        run.workflow.match_population_indices(step_index), run.workflow.match_input_indices(step_index),
                    ) if run.workflow.steps[population_index].name == probe.region.of.set)
                    discovered = sky_probe_inputs(probe, candidate_views_by_step[event_owner].portfolios,
                                                   original_step_run.endpoint_plans, registry, policy, evidence_budget, warnings,
                                                   skymap_computations=skymap_computations)
                for plan_index, plan in enumerate(original_step_run.endpoint_plans):
                    failed_ids = []
                    if plan.acquisition == "sky_history":
                        from alertissimo.orchestration.ir.steps import RetrieveMeasurementStep
                        from alertissimo.orchestration.ir.operations import Source, TargetSelector

                        portfolios = tuple(portfolio for index, results_at_plan in by_plan.items()
                                           if original_step_run.endpoint_plans[index].acquisition != "sky_history"
                                           and original_step_run.endpoint_plans[index].broker == plan.broker
                                           and original_step_run.endpoint_plans[index].origin == plan.origin
                                           for result in results_at_plan
                                           for portfolio in normalized_execution_cache[result.internal_execution_id.value])
                        ids = _candidate_ids_by_origin_from_view(StepPortfolioResult(
                            step_index=step_index, executions=(), materialized_portfolios=portfolios,
                        )).get(plan.origin, ())
                        context = RetrieveMeasurementStep(sources=[Source(broker=plan.broker, origin=plan.origin)],
                            target=TargetSelector(kind="object", ids=list(ids))) if ids else None
                        inputs = [(context, {"target_id": ids}, None)] if ids else []
                    elif plan.acquisition is not None and plan.candidate_input_from_plan is None:
                        inputs = discovered[plan_index]
                    elif plan.candidate_input_from_plan is None:
                        inputs = []
                        centres = set()
                        for identity, position in positions:
                            if position is None:
                                failed_ids.append(identity)
                            elif position not in centres:
                                centres.add(position)
                                inputs.append((_counterpart_cone(step, ra=position[0], dec=position[1]), {}, identity))
                    else:
                        parent = by_plan.get(plan.candidate_input_from_plan.plan_index, ())
                        portfolios = tuple(portfolio for result in parent
                                           for portfolio in normalized_execution_cache[result.internal_execution_id.value])
                        ids = _candidate_ids_by_origin_from_view(StepPortfolioResult(
                            step_index=step_index, executions=(), materialized_portfolios=portfolios,
                        )).get(plan.origin, ())
                        from alertissimo.orchestration.ir.steps import RetrievePopulationStep
                        from alertissimo.orchestration.ir.operations import TargetSelector
                        context = RetrievePopulationStep(sources=retrieval_sources(step),
                            target=TargetSelector(kind="object", ids=list(ids))) if ids else None
                        inputs = [(context, {"target_id": ids}, None)] if ids else []
                    attempts, acquired = 0, 0
                    by_plan[plan_index] = []
                    for cone, runtime, identity in inputs:
                        if plan.acquisition == "sky_map":
                            bound_plan = plan.model_copy(update={"request_params": {**plan.request_params, **runtime}})
                            runtime = {}
                        else:
                            bound_plan = plan
                        for call in bind_endpoint_calls(cone, bound_plan, registry, runtime_values=runtime):
                            calls.append(call)
                            call_indexes.append(plan_index)
                            attempts += 1
                            try:
                                produced = _execute_evidence_call(
                                    step, call, executor,
                                    budget=evidence_budget if step_index >= len(_prior_steps) else None,
                                    normalized_cache=normalized_execution_cache,
                                    validate_semantic_model=validate_semantic_model,
                                )
                            except (EndpointPaginationError, ExecutionPolicyLimitError):
                                raise
                            except Exception as error:
                                if plan.required:
                                    raise
                                warnings.append(_supplementary_warning(step_index, plan_index, plan, error))
                                produced = ()
                            if produced:
                                warnings.extend(message for message in call.endpoint_spec.output_warnings if message not in warnings)
                            if not produced and plan.required:
                                failed_ids.append(identity)
                            for result in produced:
                                acquired += 1
                                if result.internal_execution_id.value not in normalized_execution_cache:
                                    normalized_execution_cache[result.internal_execution_id.value] = normalize_execution(
                                        result, validate_semantic_model=validate_semantic_model)
                                by_plan[plan_index].append(result)
                                executions.append(result)
                                execution_indexes.append(plan_index)
                    if attempts and not acquired and plan.required:
                        raise CandidateFlowError(f"counterpart evidence unavailable for every candidate: {plan.broker}/{plan.origin}/{plan.endpoint}")
                    if not attempts:
                        vacuous.append(plan_index)
                    if failed_ids:
                        warning = (f"evidence_unavailable: {plan.broker}/{plan.origin}/{plan.endpoint} "
                                   f"for Match {step_index}: count={len(failed_ids)}, ids={failed_ids[:10]!r}")
                        if warning not in warnings:
                            warnings.append(warning)
                receipt = original_step_run.model_copy(update={
                    "state": StepRunState.SUCCEEDED,
                    "execution_ids": tuple(item.internal_execution_id.value for item in executions),
                    "execution_plan_indexes": tuple(execution_indexes),
                    "vacuous_plan_indexes": tuple(vacuous), "warnings": tuple(warnings),
                    "time_reference": step_reference,
                })
                own = StepPortfolioResult(step_index=step_index, executions=tuple(
                    ExecutionPortfolioResult(item.internal_execution_id.value,
                        normalized_execution_cache[item.internal_execution_id.value]) for item in executions
                ))
                if step.pairwise:
                    from alertissimo.orchestration.matching.pairs import match_named_portfolios, skipped_limit_notes
                    view = match_named_portfolios(run.workflow, step_index, candidate_views_by_step,
                                                  forced_payloads=forced_payloads, probed=own,
                                                  reference_time=step_reference, skipped_limits=skipped_limits,
                                                  skymap_computations=skymap_computations)
                    receipt = receipt.model_copy(update={
                        "pair_members": tuple(pair.receipt() for pair in view.pairs),
                        "skymap_computations": tuple(skymap_computations),
                        "warnings": tuple(dict.fromkeys(receipt.warnings + skipped_limit_notes(skipped_limits))),
                    })
                else:
                    view = (_prior_steps[step_index] if step_index < len(_prior_steps)
                            else match_step_portfolios(step, source_view, step_index=step_index, counterparts=own))
                updated_run = _updated_run(updated_run, receipt)
                bindings.append(StepBindingResult(step_index=step_index, bound_calls=tuple(calls), plan_indexes=tuple(call_indexes)))
                step_results.append(StepExecutionResult(step_index=step_index, executions=tuple(executions)))
                candidate_views_by_step[step_index] = view
                candidate_ids_by_origin_by_step[step_index] = _candidate_ids_by_origin_from_view(view)
            except Exception as error:
                failed = original_step_run.model_copy(update={"state": StepRunState.FAILED,
                    "execution_ids": tuple(item.internal_execution_id.value for item in executions),
                    "execution_plan_indexes": tuple(execution_indexes), "error": _error_description(error)})
                raise WorkflowExecutionError(
                    f"step_index {step_index} execution failed: {_error_description(error)}",
                    workflow_run=_updated_run(updated_run, failed), completed_steps=tuple(step_results),
                ) from error
            continue

        if isinstance(step, MatchStep) and step.pairwise:
            from alertissimo.orchestration.matching.pairs import match_named_portfolios, skipped_limit_notes
            skipped_limits = {}
            skymap_computations = dict.fromkeys(original_step_run.skymap_computations)
            view = match_named_portfolios(run.workflow, step_index, candidate_views_by_step,
                                          forced_payloads=forced_payloads, reference_time=step_reference,
                                          skipped_limits=skipped_limits, skymap_computations=skymap_computations)
            candidate_views_by_step[step_index] = view
            candidate_ids_by_origin_by_step[step_index] = _candidate_ids_by_origin_from_view(view)
            bindings.append(StepBindingResult(step_index=step_index, bound_calls=()))
            step_results.append(StepExecutionResult(step_index=step_index, executions=()))
            updated_run = _updated_run(updated_run, original_step_run.model_copy(update={
                "state": StepRunState.SUCCEEDED, "time_reference": step_reference,
                "pair_members": tuple(pair.receipt() for pair in view.pairs),
                "skymap_computations": tuple(skymap_computations),
                "warnings": tuple(dict.fromkeys(original_step_run.warnings + skipped_limit_notes(skipped_limits))),
            }))
            continue

        if isinstance(step, MatchStep):
            bindings.append(StepBindingResult(step_index=step_index, bound_calls=()))
            step_results.append(StepExecutionResult(step_index=step_index, executions=()))
            if step_index not in candidate_sources:
                continue
            try:
                reference = original_step_run.candidate_input_from
                if reference is None:
                    raise CandidateFlowError(
                        f"match step_index {step_index} has no candidate input reference"
                    )
                try:
                    source_view = candidate_views_by_step[reference.step_index]
                except KeyError as error:
                    raise CandidateFlowError(
                        "match candidate input is not available from referenced Step "
                        f"{reference.step_index} for step_index {step_index}"
                    ) from error
                view = _prior_steps[step_index] if step_index < len(_prior_steps) else match_step_portfolios(
                    step,
                    source_view,
                    step_index=step_index,
                )
                candidate_views_by_step[step_index] = view
                candidate_ids_by_origin_by_step[step_index] = (
                    _candidate_ids_by_origin_from_view(view)
                )
            except Exception as error:
                failed = original_step_run.model_copy(
                    update={
                        "state": StepRunState.FAILED,
                        "execution_ids": (),
                        "error": _error_description(error),
                    }
                )
                updated_run = _updated_run(updated_run, failed)
                raise WorkflowExecutionError(
                    f"step_index {step_index} execution failed: {_error_description(error)}",
                    workflow_run=updated_run,
                    completed_steps=tuple(step_results),
                ) from error
            continue

        if isinstance(step, PruneStep) and step.native_query is None:
            diagnostics: list[str] = []
            skymap_computations = dict.fromkeys(original_step_run.skymap_computations)
            binding = StepBindingResult(step_index=step_index, bound_calls=())
            bindings.append(binding)
            result = StepExecutionResult(step_index=step_index, executions=())
            step_results.append(result)
            try:
                reference = original_step_run.candidate_input_from
                if reference is None:
                    raise CandidateFlowError(
                        f"filter step_index {step_index} has no candidate input reference"
                    )
                try:
                    source_view = candidate_views_by_step[reference.step_index]
                except KeyError as error:
                    raise CandidateFlowError(
                        "filter candidate input is not available from referenced Step "
                        f"{reference.step_index} for step_index {step_index}"
                    ) from error
                if step_index < len(_prior_steps):
                    view = _prior_steps[step_index]
                else:
                    evidence = _component_empty_evidence(updated_run, step_results, source_view.portfolios,
                                                          step_index, graph, registry)
                    evidence.update(_detection_collection_evidence(
                        updated_run, step_results, source_view.portfolios, step_index, graph, registry,
                        normalized_execution_cache,
                    ))
                    view = _filter_view(step, step_index, source_view, diagnostics=diagnostics, reference_time=step_reference,
                                        collection_evidence=evidence, graph=graph, skymap_computations=skymap_computations,
                                        summary_evidence=summary_completion_execution_ids(run.workflow, step_results, step_index),
                                        record_execution_ids=(_record_execution_ids(normalized_execution_cache)
                                            if contains_collection_predicate(step.condition) else None))
                    view = apply_deferred_search_selection(
                        run.workflow, view, candidate_views_by_step, updated_run.steps,
                    )
                candidate_views_by_step[step_index] = view
                candidate_ids_by_origin_by_step[step_index] = (
                    _candidate_ids_by_origin_from_view(view)
                )
            except Exception as error:
                failed = original_step_run.model_copy(
                    update={
                        "state": StepRunState.FAILED,
                        "execution_ids": (),
                        "error": _error_description(error),
                    }
                )
                updated_run = _updated_run(updated_run, failed)
                raise WorkflowExecutionError(
                    f"step_index {step_index} execution failed: {_error_description(error)}",
                    workflow_run=updated_run,
                    completed_steps=tuple(step_results),
                ) from error

            succeeded = original_step_run.model_copy(
                update={
                    "state": StepRunState.SUCCEEDED, "time_reference": step_reference,
                    "execution_ids": (),
                    "error": None,
                    "skymap_computations": tuple(skymap_computations),
                    "warnings": original_step_run.warnings + tuple(
                        message for message in diagnostics if message not in original_step_run.warnings),
                }
            )
            updated_run = _updated_run(updated_run, succeeded)
            continue

        candidate_plan_indexes = tuple(
            plan_index
            for plan_index, plan in enumerate(original_step_run.endpoint_plans)
            if plan.candidate_input_from is not None
        )
        if (
            candidate_plan_indexes
            and len(candidate_plan_indexes) == len(original_step_run.endpoint_plans)
            and all(
                not candidate_ids_by_origin_by_step.get(
                    original_step_run.endpoint_plans[plan_index].candidate_input_from.step_index
                )
                for plan_index in candidate_plan_indexes
            )
        ):
            binding = StepBindingResult(step_index=step_index, bound_calls=())
            bindings.append(binding)
            result = StepExecutionResult(step_index=step_index, executions=())
            step_results.append(result)
            succeeded = original_step_run.model_copy(
                update={
                    "state": StepRunState.SUCCEEDED,
                    "execution_ids": (),
                    "vacuous_plan_indexes": candidate_plan_indexes,
                    "error": None,
                }
            )
            updated_run = _updated_run(updated_run, succeeded)
            if step_index in candidate_sources:
                material_source = None
                reference = succeeded.material_input_from
                if reference is not None:
                    material_source = candidate_views_by_step.get(reference.step_index)
                view = StepPortfolioResult(
                    step_index=step_index,
                    executions=(),
                    materialized_portfolios=(
                        material_source.portfolios if material_source is not None else None
                    ),
                )
                if isinstance(step, ConfirmStep):
                    source_reference = succeeded.material_input_from
                    if source_reference is None:
                        raise CandidateFlowError(
                            f"confirm step_index {step_index} has no material input reference"
                        )
                    source_view = candidate_views_by_step[source_reference.step_index]
                    view = confirm_step_portfolios(
                        step,
                        source_view,
                        StepPortfolioResult(step_index=step_index, executions=()),
                        step_index=step_index,
                        prior_evidence=prior_confirmation_evidence(updated_run, step_index,
                            candidate_views_by_step, step_results, registry),
                    )
                    view = apply_deferred_search_selection(
                        run.workflow, view, candidate_views_by_step, updated_run.steps,
                    )
                elif isinstance(step, PruneStep):
                    view = apply_deferred_search_selection(
                        run.workflow, view, candidate_views_by_step, updated_run.steps,
                    )
                candidate_views_by_step[step_index] = view
                candidate_ids_by_origin_by_step[step_index] = (
                    _candidate_ids_by_origin_from_view(view)
                    if view.portfolios
                    else {}
                )
            continue

        calls = []
        call_plan_indexes: list[int] = []
        vacuous_plan_indexes: list[int] = []
        executions: list[ExecutionResult] = []
        execution_plan_indexes: list[int] = []
        warnings = list(original_step_run.warnings)
        candidate_ids_by_origin_by_plan: dict[int, dict[str, tuple[str, ...]]] = {}

        for plan_index, plan in enumerate(original_step_run.endpoint_plans):
            runtime_values = None
            reference = plan.candidate_input_from
            if reference is not None:
                try:
                    candidate_ids_by_origin = candidate_ids_by_origin_by_step[
                        reference.step_index
                    ]
                except KeyError as error:
                    raise CandidateFlowError(
                        "candidate input is not available from referenced Step "
                        f"{reference.step_index} for step_index {step_index}"
                    ) from error
                candidate_ids = candidate_ids_by_origin.get(plan.origin, ())
                candidate_view = candidate_views_by_step[reference.step_index]
                if candidate_view.pairs is not None:
                    from alertissimo.orchestration.matching.pairs import pair_route_identities
                    allowed = pair_route_identities(candidate_view, plan.origin, plan.broker)
                    candidate_ids = tuple(oid for oid in candidate_ids if (plan.origin, oid) in allowed)
                if (getattr(step, "op", None) == "get_summary" and step.evidence_for is not None and graph is not None
                    and plan.native_filter_text is None):
                    material = candidate_views_by_step[original_step_run.material_input_from.step_index]
                    missing = summary_completion_ids(step, plan, material, graph)
                    candidate_ids = tuple(oid for oid in candidate_ids if oid in missing)
                if not candidate_ids:
                    vacuous_plan_indexes.append(plan_index)
                    continue
                if plan.discovery_evidence_from:
                    settled, _ = discovery_evidence(updated_run, step_index, plan,
                                                    candidate_views_by_step, step_results, registry)
                    candidate_ids = tuple(oid for oid in candidate_ids if (plan.origin, oid) not in settled)
                    if not candidate_ids:
                        vacuous_plan_indexes.append(plan_index)
                        continue
                runtime_values = {"target_id": candidate_ids}

            if plan.native_filter_text is not None and runtime_values is None and (is_search(step) or is_lookup(step)):
                candidate_ids = tuple(dict.fromkeys(
                    oid for by_origin in candidate_ids_by_origin_by_plan.values() for oid in by_origin.get(plan.origin, ())
                ))
                if not candidate_ids:
                    vacuous_plan_indexes.append(plan_index)
                    continue
                runtime_values = {"target_id": candidate_ids}

            plan_reference = plan.candidate_input_from_plan
            if plan_reference is not None:
                try:
                    candidate_ids_by_origin = candidate_ids_by_origin_by_plan[
                        plan_reference.plan_index
                    ]
                except KeyError as error:
                    raise CandidateFlowError(
                        "candidate input is not available from referenced endpoint "
                        f"plan {plan_reference.plan_index} for step_index {step_index}, "
                        f"plan_index {plan_index}"
                    ) from error
                candidate_ids = candidate_ids_by_origin.get(plan.origin, ())
                if not candidate_ids:
                    vacuous_plan_indexes.append(plan_index)
                    continue
                runtime_values = {"target_id": candidate_ids}

            try:
                position_sources = any(isinstance(path, tuple) and path[:1] == ("candidate",)
                                       for path in (plan.parameter_sources or {}).values())
                if position_sources:
                    source = candidate_views_by_step[plan.candidate_input_from.step_index]
                    bound_list = []
                    for identity, centre, ambiguous in _retrieval_positions(source, plan.origin, plan.broker):
                        if centre is None:
                            warning = "candidate_position_ambiguous" if ambiguous else "candidate_position_missing"
                            warnings.append(f"{warning}: {plan.broker}/{plan.origin}/{plan.endpoint} "
                                            f"{identity[1]}; crossmatch unknown")
                            continue
                        bound_list.extend(bind_endpoint_calls(step, plan, registry,
                            runtime_values={"ra": centre[0], "dec": centre[1]},
                            reference_time=step_reference))
                    bound = tuple(bound_list)
                    if not bound:
                        vacuous_plan_indexes.append(plan_index)
                else:
                    bound = bind_endpoint_calls(
                        step, plan, registry, runtime_values=runtime_values, reference_time=step_reference)

            except Exception as error:
                if not plan.required and not isinstance(error, EndpointPaginationError):
                    warnings.append(
                        _supplementary_warning(step_index, plan_index, plan, error)
                    )
                    continue

                partial = StepExecutionResult(
                    step_index=step_index, executions=tuple(executions)
                )
                step_results.append(partial)
                failed = original_step_run.model_copy(
                    update={
                        "state": StepRunState.FAILED,
                        "execution_ids": tuple(
                            execution.internal_execution_id.value
                            for execution in executions
                        ),
                        "execution_plan_indexes": tuple(execution_plan_indexes),
                        "vacuous_plan_indexes": tuple(vacuous_plan_indexes),
                        "warnings": tuple(warnings),
                        "error": _error_description(error),
                    }
                )
                updated_run = _updated_run(updated_run, failed)
                raise WorkflowExecutionError(
                    f"step_index {step_index} execution failed: "
                    f"{_error_description(error)}",
                    workflow_run=updated_run,
                    completed_steps=tuple(step_results),
                ) from error
            fallback_offset = None
            if _identity_order and step_index == 0:
                bound = [_ordered_root_call(call, graph, newest=False) for call in bound]
                if len(bound) == 1:
                    fallback_offset = RegistryEndpointExecutor._offset_parameters(bound[0].endpoint_spec)
                if fallback_offset is not None:
                    offset, limit = fallback_offset
                    page_size = RegistryEndpointExecutor.automatic_page_size(
                        bound[0].endpoint_spec, limit, policy.default_auto_page_size,
                    )
                    bound[0] = replace(bound[0], params={**bound[0].params, offset: 0, limit: page_size})
            plan_executions: list[ExecutionResult] = []
            if _topic_lookup_attempts and step_index == 0:
                bound = _topic_lookup_calls(
                    step, original_step_run, plan_index, registry, bound, plan_executions,
                    normalized_execution_cache, warnings, attempts=_topic_lookup_attempts,
                    reference_time=step_reference, validate_semantic_model=validate_semantic_model,
                )
            for call in bound:
                calls.append(call)
                call_plan_indexes.append(plan_index)
                try:
                    reuse_reference = plan.execution_reuse_from
                    if (plan.discovery_evidence_from and step_index >= len(_prior_steps)
                        and evidence_budget["calls"] >= evidence_budget["limit"]):
                        message = (f"evidence_topup_budget: {plan.broker}/{plan.origin}; "
                                   "unacquired evidence is unknown; narrow your search")
                        if message not in warnings:
                            warnings.append(message)
                        produced = ()
                    elif reuse_reference is None:
                        produced = _execute_evidence_call(
                            step, call, executor,
                            budget=evidence_budget if step_index >= len(_prior_steps) and _is_evidence_plan(step, plan) else None,
                            normalized_cache=normalized_execution_cache,
                            validate_semantic_model=validate_semantic_model,
                            allow_unknown=not (
                                isinstance(step, EnrichStep) and step.evidence_for is not None
                                and step.evidence_for < step_index
                            ),
                        )
                    else:
                        key = (
                            reuse_reference.step_index,
                            reuse_reference.plan_index,
                        )
                        try:
                            produced = tuple(execution_cache[key])
                        except KeyError as error:
                            raise CandidateFlowError(
                                "reused execution is not available from its declared "
                                f"owner {key}"
                            ) from error
                    if fallback_offset is not None:
                        page, = produced
                        payload = page.payload
                        if not isinstance(payload, list) or len(payload) > page_size:
                            raise EndpointPaginationError("identity-order fallback requires a bounded array page")
                        if payload and any(payload == previous.payload for previous in plan_executions):
                            raise EndpointPaginationError("identity-order fallback returned a repeated page")
                        if len(payload) == page_size:
                            if len(bound) >= policy.max_auto_pages:
                                raise ExecutionPolicyLimitError("identity-order fallback reached max_auto_pages; narrow your search")
                            bound.append(replace(call, params={**call.params, offset: call.params[offset] + page_size}))
                except _LatestWalkBudget:
                    raise
                except Exception as error:
                    if not plan.required and not isinstance(error, EndpointPaginationError):
                        warnings.append(
                            _supplementary_warning(
                                step_index, plan_index, plan, error
                            )
                        )
                        continue

                    partial = StepExecutionResult(
                        step_index=step_index, executions=tuple(executions)
                    )
                    step_results.append(partial)
                    failed = original_step_run.model_copy(
                        update={
                            "state": StepRunState.FAILED,
                            "execution_ids": tuple(
                                execution.internal_execution_id.value
                                for execution in executions
                            ),
                            "execution_plan_indexes": tuple(execution_plan_indexes),
                            "vacuous_plan_indexes": tuple(vacuous_plan_indexes),
                            "warnings": tuple(warnings),
                            "error": _error_description(error),
                        }
                    )
                    updated_run = _updated_run(updated_run, failed)
                    raise WorkflowExecutionError(
                        f"step_index {step_index} execution failed: "
                        f"{_error_description(error)}",
                        workflow_run=updated_run,
                        completed_steps=tuple(step_results),
                    ) from error

                if produced:
                    warnings.extend(message for message in call.endpoint_spec.output_warnings if message not in warnings)
                for execution in produced:
                    warnings.extend(message for message in execution.warnings if message not in warnings)
                executions.extend(produced)
                plan_executions.extend(produced)
                execution_plan_indexes.extend([plan_index] * len(produced))
                if reuse_reference is None:
                    execution_cache.setdefault((step_index, plan_index), []).extend(
                        produced
                    )

            if any(
                later.candidate_input_from_plan is not None
                and later.candidate_input_from_plan.plan_index == plan_index
                or later.native_filter_text is not None and later.candidate_input_from is None
                for later in original_step_run.endpoint_plans[plan_index + 1 :]
            ):
                view = _candidate_view_from_plan_executions(
                    original_step_run,
                    plan_index,
                    tuple(plan_executions),
                    normalized_execution_cache=normalized_execution_cache,
                    validate_semantic_model=validate_semantic_model, diagnostics=warnings,
                )
                candidate_ids_by_origin_by_plan[plan_index] = (
                    _candidate_ids_by_origin_from_view(view)
                    if view.portfolios
                    else {}
                )

        binding = StepBindingResult(
            step_index=step_index,
            bound_calls=tuple(calls),
            plan_indexes=tuple(call_plan_indexes),
            reference_time=step_reference,
        )
        bindings.append(binding)

        result = StepExecutionResult(step_index=step_index, executions=tuple(executions))
        step_results.append(result)
        unavailable = frozenset()
        checked_evidence = isinstance(step, EnrichStep) and step.evidence_for is not None and step_index >= len(_prior_steps)
        if checked_evidence:
            receipt = original_step_run.model_copy(update={"execution_plan_indexes": tuple(execution_plan_indexes),
                                                           "vacuous_plan_indexes": tuple(vacuous_plan_indexes), "warnings": tuple(warnings)})
            source = candidate_views_by_step[original_step_run.material_input_from.step_index]
            try:
                unavailable, messages = _initial_evidence_availability(step, receipt, tuple(executions), source, registry,
                    run=updated_run, earlier=candidate_views_by_step, results=step_results,
                    allow_all_unknown=_walk_root is not None, graph=graph)
                warnings.extend(messages)
            except Exception as error:
                failed = original_step_run.model_copy(update={"state": StepRunState.FAILED, "error": _error_description(error)})
                updated_run = _updated_run(updated_run, failed)
                raise WorkflowExecutionError(f"step_index {step_index} execution failed: {_error_description(error)}",
                                             workflow_run=updated_run, completed_steps=tuple(step_results)) from error
        succeeded = original_step_run.model_copy(
            update={
                "state": StepRunState.SUCCEEDED,
                "time_reference": step_reference,
                "execution_ids": tuple(
                    execution.internal_execution_id.value for execution in executions
                ),
                "execution_plan_indexes": tuple(execution_plan_indexes),
                "vacuous_plan_indexes": tuple(vacuous_plan_indexes),
                "warnings": tuple(warnings),
                "error": None,
            }
        )
        updated_run = _updated_run(updated_run, succeeded)

        if step_index < len(_prior_steps):
            view = _prior_steps[step_index]
            candidate_views_by_step[step_index] = view
            candidate_ids_by_origin_by_step[step_index] = _candidate_ids_by_origin_from_view(view)
            continue

        if step_index in candidate_sources:
            material_source = None
            reference = succeeded.material_input_from
            if reference is not None:
                try:
                    material_source = candidate_views_by_step[reference.step_index]
                except KeyError as error:
                    raise CandidateFlowError(
                        "semantic material input is not available from referenced Step "
                        f"{reference.step_index} for step_index {step_index}"
                    ) from error
            primary_run, primary_result, native = split_native_filter_results(succeeded, result)
            view = _candidate_view_from_step(
                primary_run,
                primary_result,
                material_source=None if isinstance(step, PruneStep) else material_source,
                normalized_execution_cache=normalized_execution_cache,
                graph=graph,
                checked_evidence=checked_evidence,
                validate_semantic_model=validate_semantic_model, diagnostics=warnings,
            )
            view = _prune_unavailable_evidence(view, unavailable)
            view = apply_classification_selection(step, view)
            view = apply_cone_separation(step, apply_time_selection(step, succeeded, view))
            if isinstance(step, EnrichStep) or is_lookup(step) or is_search(step) and step.native_query is not None:
                view = filter_material_view(step, view, updated_run, step_results, graph=graph, registry=registry,
                                            cache=normalized_execution_cache, diagnostics=warnings)
            view = apply_folded_native_filters(
                succeeded, native, view, normalized_execution_cache,
                validate_semantic_model=validate_semantic_model, diagnostics=warnings,
            )
            view = apply_search_selection(step, view, succeeded)
            if isinstance(step, EnrichStep):
                view = apply_deferred_search_selection(run.workflow, view, candidate_views_by_step, updated_run.steps)
            if isinstance(step, PruneStep):
                view = filter_material_view(step, native_filter_view(material_source, view), updated_run, step_results,
                                            graph=graph, registry=registry, cache=normalized_execution_cache,
                                            diagnostics=warnings)
                view = apply_deferred_search_selection(run.workflow, view, candidate_views_by_step, updated_run.steps)
            if isinstance(step, ConfirmStep):
                source_reference = succeeded.material_input_from
                if source_reference is None:
                    raise CandidateFlowError(
                        f"confirm step_index {step_index} has no material input reference"
                    )
                try:
                    source_view = candidate_views_by_step[source_reference.step_index]
                except KeyError as error:
                    raise CandidateFlowError(
                        "confirm material input is not available from referenced Step "
                        f"{source_reference.step_index} for step_index {step_index}"
                    ) from error
                view = confirm_step_portfolios(
                    step,
                    source_view,
                    StepPortfolioResult(
                        step_index=step_index,
                        executions=view.executions,
                    ),
                    step_index=step_index,
                    prior_evidence=prior_confirmation_evidence(updated_run, step_index,
                        candidate_views_by_step, step_results, registry),
                )
                view = apply_deferred_search_selection(
                    run.workflow, view, candidate_views_by_step, updated_run.steps,
                )
            if tuple(warnings) != succeeded.warnings:
                succeeded = succeeded.model_copy(update={"warnings": tuple(warnings)})
                updated_run = _updated_run(updated_run, succeeded)
            candidate_views_by_step[step_index] = view
            candidate_ids_by_origin_by_step[step_index] = (
                _candidate_ids_by_origin_from_view(view)
            )

    execution_result = WorkflowExecutionResult(
        run=updated_run,
        steps=tuple(step_results),
    )
    normalized = normalize_workflow_execution(
        execution_result,
        validate_semantic_model=validate_semantic_model,
        normalized_execution_cache=normalized_execution_cache,
        preserved_steps=(_prior_steps or ((_walk_root[3],) if _walk_root is not None else ())),
        _allow_partial_evidence=_walk_root is not None,
        **({"graph": graph, "registry": registry} if graph is not None else {}),
    )
    if normalized.run is not execution_result.run:
        execution_result = WorkflowExecutionResult(run=normalized.run, steps=execution_result.steps)
    return StagedWorkflowResult(
        execution=execution_result,
        bindings=tuple(bindings),
        normalized=normalized,
    )


__all__ = [
    "CandidateFlowError",
    "StagedWorkflowResult",
    "execute_staged_workflow_run",
]


class _LatestWalkBudget(ExecutionPolicyLimitError):
    """Stop an ordered walk at its own call budget."""


class _RecencyOrderViolation(ValueError):
    def __init__(self, plan):
        self.route = f"{plan.broker}/{plan.origin}/{plan.endpoint}"
        super().__init__(self.route)


def _walk_eligible(run, graph):
    from alertissimo.orchestration.ir.steps import RetrievePopulationStep
    if not run.steps or not is_search(run.workflow.steps[0]):
        return False
    search = run.workflow.steps[0]
    if search.native_query is not None or search.recency is None or search.semantic_type != "summary":
        return False
    boundary = search.recency.after or 0
    if any(not isinstance(step, (EnrichStep, PruneStep, ConfirmStep, DeriveStep)) for step in run.workflow.steps[1:boundary + 1]):
        return False
    plans = run.steps[0].endpoint_plans
    return bool(plans) and all(
        plan.candidate_input_from_plan is None and plan.execution_reuse_from is None
        and (binding := graph.latest_selection_for(plan.broker, plan.origin, plan.endpoint)) is not None
        and binding.order == "newest_first"
        for plan in plans
    )


def _ordered_root_call(call, graph, *, newest):
    """Use the explicit claim and mapped columns, never ordering parameter names."""
    from alertissimo.data_layer.transforms.sql import newest_first_conditions
    from alertissimo.data_layer.runtime.capability_graph import canonical_semantic_path
    plan, spec = call.endpoint_plan, call.endpoint_spec
    binding = graph.latest_selection_for(plan.broker, plan.origin, plan.endpoint)
    if binding is None or binding.order != "newest_first":
        return call
    params = dict(call.params)
    fields = graph.fields_for_endpoint(plan.broker, plan.origin, plan.endpoint)
    recency = {item.raw_field for item in fields if canonical_semantic_path(item.semantic_path) == binding.path}
    identities = {item.raw_field for item in fields if canonical_semantic_path(item.semantic_path) == "summary.identity.object_id"}
    predicates = graph.request_constraints_for(plan.broker, plan.origin, plan.endpoint)
    sql = [item for item in predicates if item.sql_column is not None]
    if sql:
        if newest:
            columns = {item.sql_column for item in sql if item.semantic_path == binding.path}
            identity_columns = {item.sql_order_by for item in sql}
            if len(columns) != 1 or len(identity_columns) != 1:
                raise CandidateFlowError("newest-first SQL lacks unambiguous mapped recency and identity")
            # All ordinary fragments are conjoined in their original identity
            # order first. Only a walk rewrites the final compiled ORDER BY.
            parameters = {item.parameter for item in sql}
            if len(parameters) != 1:
                raise CandidateFlowError("newest-first SQL requires one compiled condition parameter")
            name = next(iter(parameters))
            params[name] = newest_first_conditions(params[name], recency_column=next(iter(columns)),
                                                   identity_column=next(iter(identity_columns)))
    elif not newest:
        if len(identities) != 1:
            raise CandidateFlowError("complete fallback requires one mapped identity ordering")
        for assignment in binding.params:
            value = assignment.source.value
            if value in recency:
                params[assignment.parameter] = next(iter(identities))
            elif value == "DESC":
                params[assignment.parameter] = "ASC"
    return replace(call, params=params)


def _execute_latest_walk(run, registry, executor, graph, *, validate_semantic_model, reference_time):
    """Visit an ordered prefix using the existing staged evaluator for each identity.

    Cursor state is transient. Actual bound calls, results, exhaustion and cutoff
    are retained in the existing occurrence-aligned execution objects for replay.
    No predicate/quorum evaluator or provider-specific routing lives in this loop.
    """
    import heapq
    from alertissimo.orchestration.ir.steps import RetrievePopulationStep
    from alertissimo.orchestration.runtime.models import LatestWalkCutoff, LatestWalkReceipt
    from alertissimo.orchestration.normalization.normalize import _normalize_planned_step
    from alertissimo.orchestration.normalization.selection import SearchSelectionError, walk_position

    policy = getattr(executor, "policy", None) or load_execution_policy()
    clock = reference_time or datetime.now(timezone.utc)
    search = run.workflow.steps[0]
    boundary = search.recency.after or 0
    prefix_workflow = run.workflow.model_copy(update={"steps": run.workflow.steps[:boundary + 1]})
    prefix_run = run.model_copy(update={"workflow": prefix_workflow, "steps": run.steps[:boundary + 1]})
    evidence_budget = {"calls": 0, "limit": policy.evidence_max_calls, "source": policy.source_path}

    class CountedExecutor:
        def __init__(self):
            self.policy, self.calls = policy, 0

        def execute(self, broker, origin, endpoint, params=None, headers=None):
            if self.calls >= policy.evidence_latest_walk_max_calls:
                raise _LatestWalkBudget
            self.calls += 1
            result = executor.execute(broker, origin, endpoint, params=params, headers=headers)
            return replace(result, execution_provenance=replace(result.execution_provenance,
                params={**dict(params or {}), **dict(result.execution_provenance.params)}))

    counted = CountedExecutor()
    root_calls, root_executions, walk_warnings = [], [], []
    exhausted = set()
    attempted = []
    last_examined = None
    normalized_cache = {}

    def root_snapshot(cutoff, *, budget_exhausted=False):
        calls = sorted(root_calls, key=lambda pair: pair[0])
        results = sorted(root_executions, key=lambda pair: pair[0])
        receipt = LatestWalkReceipt(
            status="budget_exhausted" if budget_exhausted else "completed",
            exhausted_plan_indexes=tuple(sorted(exhausted)), cutoff=cutoff,
        )
        owner = run.steps[0].model_copy(update={
            "state": StepRunState.SUCCEEDED, "latest_walk": receipt,
            "time_reference": clock if endpoint_time_context(search) is not None else None,
            "execution_ids": tuple(item.internal_execution_id.value for _, item in results),
            "execution_plan_indexes": tuple(index for index, _ in results),
            "warnings": (*run.steps[0].warnings, *walk_warnings),
        })
        result = StepExecutionResult(step_index=0, executions=tuple(item for _, item in results))
        binding = StepBindingResult(step_index=0, bound_calls=tuple(call for _, call in calls),
            plan_indexes=tuple(index for index, _ in calls), reference_time=owner.time_reference)
        return owner, result, binding

    def rows(payload):
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            return payload["items"]
        if isinstance(payload, list):
            return payload
        raise CandidateFlowError("ordered discovery must return an array or items array")

    def row_position(execution, row, plan):
        payload = dict(execution.payload, items=[row]) if isinstance(execution.payload, dict) else [row]
        portfolios = normalize_execution(replace(execution, payload=payload), validate_semantic_model=validate_semantic_model)
        if len(portfolios) != 1:
            raise CandidateFlowError("ordered discovery row lacks one mapped identity")
        return walk_position(portfolios[0], time_scale=plan.recency_time_scale)

    def stream(index, plan):
        bound, = bind_endpoint_calls(search, plan, registry, reference_time=clock)
        bound = _ordered_root_call(bound, graph, newest=True)
        spec = bound.endpoint_spec
        page_contract = RegistryEndpointExecutor._page_parameters(spec)
        offset_contract = RegistryEndpointExecutor._offset_parameters(spec)
        if page_contract is None and offset_contract is None:
            raise CandidateFlowError("ordered discovery lacks declared pagination")
        size = policy.default_auto_page_size
        size_parameter = (page_contract or offset_contract)[1]
        if size_parameter is not None:
            size = RegistryEndpointExecutor.automatic_page_size(spec, size_parameter, size)
        if offset_contract:
            # When the page policy permits it, retain a pair of rows to
            # detect inverted ordering even for a one-object request.
            size = min(size, max(2, search.recency.count))
        previous = None
        seen = set()
        group = []
        page_number = 0
        while True:
            if page_number >= policy.max_auto_pages:
                raise ExecutionPolicyLimitError("ordered discovery reached max_auto_pages; narrow your search")
            params = dict(bound.params)
            if page_contract:
                params[page_contract[0]] = page_number + 1
                if page_contract[1]:
                    params[page_contract[1]] = size
            else:
                params[offset_contract[0]] = page_number * size
                params[offset_contract[1]] = size
            call = replace(bound, params=params)
            execution = execute_bound_call(call, counted)
            root_calls.append((index, call))
            root_executions.append((index, execution))
            page_number += 1
            values = rows(execution.payload)
            payload = execution.payload
            if isinstance(payload, dict) and ("has_next" in payload or "next" in payload):
                ended = not bool(payload.get("has_next")) and payload.get("next") is None
            elif isinstance(payload, dict) and type(payload.get("total")) is int:
                ended = page_number * size >= payload["total"]
            else:
                ended = len(values) < size
            if ended:
                exhausted.add(index)
            positions = []
            prior_pages = set(seen)
            for row_index, row in enumerate(values):
                position = row_position(execution, row, plan)
                if page_contract and row_index == 0 and previous is not None and position[0] == previous[0]:
                    note = (f"{plan.broker}/{plan.origin}: newest-first paging crossed a page boundary "
                            "inside one exposure; objects may be missed")
                    if note not in walk_warnings:
                        walk_warnings.append(note)
                if (previous is not None and (position[0] < previous[0]
                    or offset_contract and position < previous)) or position[1:] in prior_pages:
                    raise _RecencyOrderViolation(plan)
                previous = position
                seen.add(position[1:])
                positions.append(position)
            # SQL explicitly orders ties by identity. A one-column native API
            # must deliver the whole equal-MJD group before local ID ordering;
            # repeated identities expose unstable paging and trigger fallback.
            for position in positions:
                if offset_contract:
                    yield position
                else:
                    if group and position[0] != group[0][0]:
                        yield from sorted(group)
                        group = []
                    group.append(position)
            if ended:
                if group:
                    yield from sorted(group)
                return

    def combine(fresh=None, *, fallback=False, budget_exhausted=False):
        length = len(run.steps) if fresh is not None else len(prefix_run.steps)
        workflow = run.workflow if fresh is not None else prefix_workflow
        owners, results, bindings = [], [], []
        root_owner, root_result, root_binding = root_snapshot(last_examined, budget_exhausted=budget_exhausted)
        for index in range(length):
            old_results, old_calls, old_warnings = [], [], []
            if index == 0:
                old_warnings.extend(root_owner.warnings)
                indexes = root_owner.execution_plan_indexes
                old_results = list(zip(indexes, root_result.executions))
                old_calls = list(zip(root_binding.plan_indexes, root_binding.bound_calls))
            else:
                for mini in attempted:
                    if index >= len(mini.run.steps):
                        continue
                    step = mini.run.steps[index]
                    actual = mini.execution.steps[index].executions
                    indexes = step.execution_plan_indexes or tuple(range(len(actual)))
                    old_results.extend(zip(indexes, actual))
                    binding = mini.bindings[index]
                    old_calls.extend(zip(binding.plan_indexes, binding.bound_calls))
                    old_warnings.extend(step.warnings)
            discarded = tuple(dict.fromkeys(item.internal_execution_id.value for _, item in old_results)) if fallback else ()
            if fresh is not None:
                owner = fresh.run.steps[index]
                actual = fresh.execution.steps[index].executions
                indexes = owner.execution_plan_indexes or tuple(range(len(actual)))
                new_results = list(zip(indexes, actual))
                binding = fresh.bindings[index]
                new_calls = list(zip(binding.plan_indexes, binding.bound_calls))
            else:
                owner = root_owner if index == 0 else (
                    attempted[-1].run.steps[index] if attempted else prefix_run.steps[index])
                new_results, new_calls = [], []
            all_results = sorted(old_results + new_results, key=lambda pair: pair[0])
            # Reused calls reference a physical execution once, even if many
            # candidates were evaluated against it.
            unique = {}
            for position, item in all_results:
                unique.setdefault((position, item.internal_execution_id.value), (position, item))
            all_results = list(unique.values())
            all_calls = sorted(old_calls + new_calls, key=lambda pair: pair[0])
            called = {position for position, _ in (new_calls if fallback else all_calls)}
            executed = {position for position, item in all_results if item.internal_execution_id.value not in discarded}
            vacuous = tuple(position for position, plan in enumerate(owner.endpoint_plans)
                            if position not in called and position not in executed
                            and (plan.candidate_input_from is not None or plan.candidate_input_from_plan is not None))
            receipt = None
            warnings = (tuple(dict.fromkeys((*owner.warnings, *walk_warnings))) if fallback and index == 0
                        else owner.warnings if fallback else tuple(dict.fromkeys(old_warnings)))
            if index == 0 and budget_exhausted:
                warnings += (f"latest walk reached its call budget; scanned the {len(attempted):,} newest objects; "
                             f"{passed:,} passed",)
            if index == 0 or fallback and (old_calls or old_results):
                receipt = (LatestWalkReceipt(status="fell_back", exhausted_plan_indexes=(tuple(range(len(owner.endpoint_plans))) if index == 0 else ()) ,
                                            discarded_execution_ids=discarded)
                           if fallback else root_owner.latest_walk)
            owner = owner.model_copy(update={
                "state": StepRunState.SUCCEEDED, "latest_walk": receipt,
                "execution_ids": tuple(item.internal_execution_id.value for _, item in all_results),
                "execution_plan_indexes": tuple(position for position, _ in all_results),
                "vacuous_plan_indexes": vacuous, "warnings": warnings, "error": None,
            })
            owners.append(owner)
            results.append(StepExecutionResult(step_index=index, executions=tuple(item for _, item in all_results)))
            bindings.append(StepBindingResult(step_index=index, bound_calls=tuple(call for _, call in all_calls),
                                             plan_indexes=tuple(position for position, _ in all_calls),
                                             reference_time=owner.time_reference))
        combined_run = run.model_copy(update={"workflow": workflow, "steps": tuple(owners)})
        execution = WorkflowExecutionResult(run=combined_run, steps=tuple(results))
        normalized = normalize_workflow_execution(execution, graph=graph, registry=registry,
                                                  validate_semantic_model=validate_semantic_model)
        execution = replace(execution, run=normalized.run)
        return StagedWorkflowResult(execution=execution, bindings=tuple(bindings), normalized=normalized)

    def finish(prefix, tail_executor):
        if boundary + 1 == len(run.steps):
            return prefix
        return execute_staged_workflow_run(run, registry, tail_executor, graph=graph,
            reference_time=clock, validate_semantic_model=validate_semantic_model,
            _disable_walk=True, _prior_steps=prefix.normalized.steps, _preserved_execution=prefix,
            _evidence_budget=evidence_budget)

    passed = 0
    try:
        streams = [iter(stream(index, plan)) for index, plan in enumerate(run.steps[0].endpoint_plans)]
        heap = []
        for index, iterator in enumerate(streams):
            position = next(iterator, None)
            if position is not None:
                heapq.heappush(heap, (position, index))
        visited = set()
        while heap:
            position, index = heapq.heappop(heap)
            identity = position[1:]
            if identity not in visited:
                cutoff = LatestWalkCutoff(mjd=-position[0], origin=position[1], object_id=position[2])
                root_owner, root_result, root_binding = root_snapshot(cutoff)
                probe_run = prefix_run.model_copy(update={"steps": (root_owner, *prefix_run.steps[1:])})
                own = _normalize_planned_step(root_result, root_owner, probe_run, normalized_cache,
                                              validate_semantic_model=validate_semantic_model, graph=graph)
                # A native window can be an overbroad response. Recheck its
                # membership before acquiring evidence or counting a survivor;
                # the preserved probe view will not be selected again later.
                own = apply_cone_separation(search, apply_time_selection(search, root_owner, own))
                view = StepPortfolioResult(step_index=0, executions=own.executions,
                    materialized_portfolios=tuple(p for p in own.portfolios if summary_object_identity(p) == identity))
                mini = execute_staged_workflow_run(prefix_run, registry, counted, graph=graph,
                    reference_time=clock, validate_semantic_model=validate_semantic_model,
                    _disable_walk=True, _walk_root=(root_owner, root_result, root_binding, view),
                    _evidence_budget=evidence_budget)
                attempted.append(mini)
                visited.add(identity)
                last_examined = cutoff
                passed += bool(mini.normalized.steps[-1].portfolios)
                if passed >= search.recency.count:
                    break
            next_position = next(streams[index], None)
            if next_position is not None:
                heapq.heappush(heap, (next_position, index))
        else:
            last_examined = None  # Every stream and every delivered candidate was examined.
        if not attempted:
            root_owner, root_result, root_binding = root_snapshot(None)
            view = StepPortfolioResult(step_index=0, executions=(), materialized_portfolios=())
            attempted.append(execute_staged_workflow_run(prefix_run, registry, counted, graph=graph,
                reference_time=clock, validate_semantic_model=validate_semantic_model, _disable_walk=True,
                _walk_root=(root_owner, root_result, root_binding, view), _evidence_budget=evidence_budget))
        return finish(combine(), executor)
    except _LatestWalkBudget:
        return finish(combine(budget_exhausted=True), executor)
    except _RecencyOrderViolation as error:
        try:
            fresh = execute_staged_workflow_run(run, registry, counted, graph=graph,
                reference_time=clock, validate_semantic_model=validate_semantic_model,
                _disable_walk=True, _identity_order=True, _evidence_budget=evidence_budget)
        except _LatestWalkBudget as exhausted_budget:
            message = "latest walk reached its call budget during identity-order fallback; narrow your search"
            owner, result, _ = root_snapshot(last_examined)
            failed = owner.model_copy(update={"state": StepRunState.FAILED, "latest_walk": None, "error": message})
            raise WorkflowExecutionError(message, workflow_run=_updated_run(run, failed),
                                         completed_steps=(result,)) from exhausted_budget
        result = combine(fresh, fallback=True)
        owner = result.run.steps[0]
        warning = f"recency_order_violation: {error.route}; discarded walk results and evaluated complete discovery"
        owners = (owner.model_copy(update={"warnings": owner.warnings + (warning,)}), *result.run.steps[1:])
        updated = result.run.model_copy(update={"steps": owners})
        return replace(result, execution=replace(result.execution, run=updated),
                       normalized=replace(result.normalized, run=updated))
    except (EndpointPaginationError, CandidateFlowError, SearchSelectionError) as error:
        owner, result, _ = root_snapshot(last_examined)
        failed = owner.model_copy(update={"state": StepRunState.FAILED, "latest_walk": None,
                                          "error": _error_description(error)})
        raise WorkflowExecutionError(str(error), workflow_run=_updated_run(run, failed),
                                     completed_steps=(result,)) from error
