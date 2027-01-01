"""Bridge successful orchestration results to data-layer normalization."""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_search, is_lookup, retrieval_sources

from dataclasses import replace
from hashlib import sha256
from math import isfinite
from uuid import uuid4

from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.representations import (
    InternalEdgeId, InternalPortfolioId, InternalRecordId, Portfolio,
)
from alertissimo.data_layer.runtime.record_builder import (
    _bound_target_ids, _semantic_identifier, build_portfolios_from_execution,
)
from alertissimo.data_layer.runtime.classification_headline import (
    classification_derived_reference, is_headline_record, materialize_headlines, materialize_native_classifications,
)
from alertissimo.orchestration.ir.steps import (
    ConfirmStep,
    DeriveStep,
    PruneStep,
    RecencyStep,
    RetrieveClassificationStep,
    EnrichStep,
    RetrievePopulationStep,
    MatchStep,
    DeriveLightcurveStep,
    Step,
)
from alertissimo.orchestration.ir.predicates import (
    and_predicates,
)
from alertissimo.orchestration.ir.predicates import (
    Predicate, contains_collection_predicate, contains_container_reference, iter_semantic_references,
)
from alertissimo.orchestration.runtime import (
    EndpointPlan,
    EndpointPlanRef,
    StepExecutionResult,
    StepRun,
    StepRunState,
    WorkflowExecutionResult,
    WorkflowRun,
)

from .models import (
    ExecutionPortfolioResult,
    StepPortfolioResult,
    WorkflowPortfolioResult,
    consolidate_portfolios,
    portfolio_record_types,
    summary_object_identity,
)
from .predicate import prune_portfolios
from .selection import (
    active_step_execution, apply_walk_cutoff,
    apply_deferred_search_selection, apply_search_selection, apply_time_selection,
    validate_time_selection_payloads, validate_latest_selection_payloads,
)


class WorkflowNormalizationAlignmentError(ValueError):
    """Raised before normalization when runtime results are cross-wired."""


def apply_classification_selection(step: Step, view: StepPortfolioResult) -> StepPortfolioResult:
    """Select a Get's classifier in its semantic view, keeping execution audit intact.

    Selection is restricted to records from the requested provider/survey sources.
    Raw normalization and prior Step snapshots remain immutable; a missing model
    yields no classification records for that source, rather than another model.
    """
    if view.pairs is not None:
        def selected(member):
            branch = StepPortfolioResult(view.step_index, (), materialized_portfolios=(member.portfolio,))
            portfolio, = apply_classification_selection(step, branch).portfolios
            return replace(member, portfolio=portfolio)

        return replace(view, pairs=tuple(replace(pair, members=tuple(selected(member) for member in pair.members))
                                         for pair in view.pairs))
    if isinstance(step, PruneStep):
        return view  # Filtering retains the stored interpretation of its input.
    if not isinstance(step, RetrieveClassificationStep) or step.classifier is None:
        return replace(
            view, materialized_portfolios=tuple(materialize_headlines(
                p, include_missing=isinstance(step, RetrieveClassificationStep),
            ) for p in view.portfolios),
        )
    requested = _semantic_identifier(step.classifier)
    selected = []
    changed = False
    for portfolio in view.portfolios:
        executions = {item.internal_execution_id: item for item in portfolio.executions}
        removed = set()
        for record in portfolio.records:
            # A method-specific view does not claim to contain the material
            # needed to choose the default across methods.
            if is_headline_record(record):
                if not retrieval_sources(step) or any(
                    source.broker in (None, record.get("best.broker"))
                    and source.origin in (None, record.get("best.survey")) for source in retrieval_sources(step)
                ):
                    removed.add(record.internal_record_id)
                continue
            noun, _, qualifiers = record.semantic_type.partition("@")
            if noun != "classification" or record.internal_source is None:
                continue
            execution = executions.get(record.internal_source.internal_execution_id)
            if execution is None or retrieval_sources(step) and not any(
                (source.broker is None or source.broker == execution.broker)
                and (source.origin is None or source.origin == execution.origin)
                for source in retrieval_sources(step)
            ):
                continue
            producer = qualifiers.partition(":")[0]
            if producer != requested:
                removed.add(record.internal_record_id)
        if not removed:
            selected.append(portfolio)
            continue
        changed = True
        identifier = InternalPortfolioId(f"portfolio:{uuid4()}")
        edges = []
        for edge in portfolio.edges:
            if any(isinstance(value, InternalRecordId) and value in removed for value in (edge.subject, edge.target)):
                continue
            if portfolio.internal_portfolio_id in (edge.subject, edge.target):
                edge = replace(
                    edge, internal_edge_id=InternalEdgeId(f"edge:{uuid4()}"),
                    subject=identifier if edge.subject == portfolio.internal_portfolio_id else edge.subject,
                    target=identifier if edge.target == portfolio.internal_portfolio_id else edge.target,
                )
            edges.append(edge)
        selected.append(replace(
            portfolio, internal_portfolio_id=identifier,
            records=tuple(record for record in portfolio.records if record.internal_record_id not in removed),
            edges=tuple(edges),
        ))
    if not changed:
        selected = view.portfolios
    return replace(
        view, materialized_portfolios=tuple(materialize_native_classifications(p) for p in selected),
    )


def _retrieval_positions(source, origin, broker):
    """Yield (identity, centre, is_ambiguous) in candidate binding order.

    The retrieving broker owns the centre whenever it has a summary.
    """
    prefix = f"summary@{origin}:"
    for portfolio in source.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None or identity[0] != origin:
            continue
        summaries = [record for record in portfolio.records if record.semantic_type.startswith(prefix)]
        owned = [record for record in summaries if record.semantic_type == prefix + broker]
        positions = set()
        for record in owned or summaries:
            try:
                ra, dec = record.get("position.ra"), record.get("position.dec")
                if isinstance(ra, bool) or isinstance(dec, bool):
                    continue
                ra, dec = float(ra), float(dec)
            except (TypeError, ValueError, OverflowError):
                continue
            if isfinite(ra) and isfinite(dec) and 0 <= ra < 360 and -90 <= dec <= 90:
                positions.add((ra, dec))
        yield identity, next(iter(positions)) if len(positions) == 1 else None, len(positions) > 1


def _candidate_position_owners(step_run, executions, source):
    """Align every positional receipt, including empty ones, with its candidate.

    Binding and replay use the same retrieval-specific centre and candidate order. A
    receipt advances that order once, irrespective of its number of catalogues.
    Raw receipts remain unmodified; no candidate identity is invented in them.
    """
    by_route = {}
    assigned, owners = {}, {}
    indexes = step_run.execution_plan_indexes or tuple(range(len(executions)))
    for plan_index, execution in zip(indexes, executions):
        plan = step_run.endpoint_plans[plan_index]
        sources = plan.parameter_sources or {}
        names = [next((name for name, path in sources.items()
                       if path == ("candidate", "summary", "position", axis)), None)
                 for axis in ("ra", "dec")]
        if None in names:
            continue
        route = (plan.origin, plan.broker)
        if route not in by_route:
            by_position = {}
            for identity, centre, _ in _retrieval_positions(source, *route):
                if centre is not None:
                    by_position.setdefault(centre, []).append(identity)
            by_route[route] = by_position
        position = tuple(execution.execution_provenance.params.get(name) for name in names)
        matches = by_route[route].get(position, ())
        key = (plan_index, position)
        index = assigned.get(key, 0)
        if index >= len(matches):
            raise WorkflowNormalizationAlignmentError("positional receipt has no candidate owner")
        owners[execution.internal_execution_id.value] = matches[index]
        assigned[key] = index + 1
    return owners


def _initial_evidence_availability(step, step_run, executions, source, registry, *, run=None, earlier=(), results=(),
                                   allow_all_unknown=False, graph=None):
    """Recover failed identity coverage from existing required-call receipts."""
    if not isinstance(step, EnrichStep) or step.evidence_for is None:
        return frozenset(), ()
    candidates = {identity for portfolio in source.portfolios
                  for identity in (summary_object_identity(portfolio),) if identity is not None}
    from alertissimo.orchestration.matching.pairs import pair_route_identities

    def population_for(origin, broker):
        if source.pairs is not None:
            return pair_route_identities(source, origin, broker)
        return {identity for identity in candidates if identity[0] == origin}

    failed_by_route = {}
    position_owners = _candidate_position_owners(step_run, executions, source)
    positional_routes = set()
    discovery_routes = set()
    indexes = step_run.execution_plan_indexes or tuple(range(len(executions)))
    for index, plan in enumerate(step_run.endpoint_plans):
        if not plan.required or index in step_run.vacuous_plan_indexes and not plan.discovery_evidence_from:
            continue
        route = (plan.origin, plan.broker)
        if any(isinstance(path, tuple) and path[:1] == ("candidate",)
               for path in (plan.parameter_sources or {}).values()):
            positional_routes.add(route)
        population = population_for(*route)
        if step.op == "get_summary" and graph is not None:
            requested = summary_completion_ids(step, plan, source, graph)
            population = {identity for identity in population if identity[1] in requested}
        covered = set(population) if plan.execution_reuse_from is not None else set()
        if plan.discovery_evidence_from and run is not None:
            from alertissimo.orchestration.confirmation.confirm import discovery_evidence
            settled, _ = discovery_evidence(run, step_run.step_index, plan, earlier, results, registry)
            covered.update(settled)
            if index in step_run.vacuous_plan_indexes and population - set(settled):
                raise WorkflowNormalizationAlignmentError("vacuous discovery evidence has unresolved candidate inputs")
            discovery_routes.add(route)
        for owner, execution in zip(indexes, executions):
            if owner == index:
                if execution.internal_execution_id.value in position_owners:
                    covered.add(position_owners[execution.internal_execution_id.value])
                covered.update((plan.origin, str(oid)) for oid in _bound_target_ids(
                    execution, providers_root=registry.root,
                ))
        failed_by_route.setdefault(route, set()).update(population - covered)
    warnings = []
    failed = set()
    for (origin, broker), missing in sorted(failed_by_route.items()):
        if not missing:
            continue
        population = population_for(origin, broker)
        sample = [oid for _, oid in sorted(missing)[:10]]
        if run is not None and run.workflow.steps[step.evidence_for].op in {
            "lightcurve", "color_magnitude", "color_color", "classify",
        }:
            stage = "derive"
        else:
            stage = "Filter" if step.op == "get_summary" else "initial Filter"
        message = (f"evidence_unavailable: {origin}/{broker}/{step.op} for {stage} "
                   f"{step.evidence_for}: count={len(missing)}, ids={sample!r}")
        if step.op == "get_summary" or step.evidence_for < step_run.step_index:
            warnings.append(message)
            continue  # A different Boolean arm can still establish the condition.
        budget_unknown = any(warning.startswith("evidence_topup_budget:") for warning in step_run.warnings)
        if missing == population and not budget_unknown and not allow_all_unknown:
            raise WorkflowNormalizationAlignmentError("all requested candidates lack required evidence; " + message)
        if (origin, broker) in positional_routes:
            # Missing coordinates leave this route's assertions unknown. Keep
            # the candidate so the whole predicate can still resolve an OR.
            warnings.append(message)
            continue
        if (origin, broker) in discovery_routes:
            failed.update((survey, oid, broker) for survey, oid in missing)
        else:
            failed.update(missing)
        warnings.append(message)
    return frozenset(failed), tuple(warnings)


def summary_completion_ids(step, plan, source, graph):
    """Keep only objects missing a summary field this call can provide."""
    from alertissimo.orchestration.ir.predicates import ExistsPredicate
    from alertissimo.orchestration.validation import predicate_material_gaps

    fields = graph.fields_for_endpoint(plan.broker, plan.origin, plan.endpoint, semantic_record_noun="summary")
    components = tuple(ref for ref in step.required_components
                       if not predicate_material_gaps(ExistsPredicate(reference=ref), fields, broker=plan.broker))
    product = f"summary@{plan.origin}:{plan.broker}"
    return frozenset(identity[1] for portfolio in source.portfolios
                     if (identity := summary_object_identity(portfolio)) is not None and identity[0] == plan.origin
                     and (not components or any(not any(
                         record.semantic_type == product and record.get(ref.field_path) is not None
                         for record in portfolio.records
                     ) for ref in components)))


def native_filter_view(source, own):
    """Restrict the working set by a broker's matching IDs without replacing its evidence."""
    matches = {summary_object_identity(portfolio) for portfolio in own.portfolios} - {None}
    return StepPortfolioResult(step_index=own.step_index, executions=own.executions,
                               materialized_portfolios=tuple(
                                   portfolio for portfolio in source.portfolios
                                   if summary_object_identity(portfolio) in matches
                               ))


def summary_completion_execution_ids(workflow, results, before_step):
    return frozenset(
        execution.internal_execution_id.value
        for step, result in zip(workflow.steps[:before_step], results)
        if step.op == "get_summary" and step.evidence_for is not None
        for execution in result.executions
    )


def _prune_unavailable_evidence(view, unavailable):
    if not unavailable:
        return view
    if view.pairs is not None:
        return replace(view, pairs=tuple(pair for pair in view.pairs if all(
            summary_object_identity(member.portfolio) not in unavailable for member in pair.members
        )))
    selected = []
    for portfolio in view.portfolios:
        identity = summary_object_identity(portfolio)
        if identity in unavailable:
            continue
        masked = {item[2] for item in unavailable if len(item) == 3 and item[:2] == identity}
        records = tuple(record for record in portfolio.records
                        if not (record.semantic_type.startswith("classification@")
                                and record.semantic_type.partition(":")[2] in masked))
        removed = {record.internal_record_id for record in portfolio.records} - {record.internal_record_id for record in records}
        if not removed:
            selected.append(portfolio)
            continue
        digest = sha256((portfolio.internal_portfolio_id.value + ":unknown:" +
                         ",".join(sorted(item.value for item in removed))).encode()).hexdigest()
        identifier = InternalPortfolioId(f"portfolio:{digest}")
        edges = []
        for edge in portfolio.edges:
            if edge.subject in removed or edge.target in removed:
                continue
            subject = identifier if edge.subject == portfolio.internal_portfolio_id else edge.subject
            target = identifier if edge.target == portfolio.internal_portfolio_id else edge.target
            if (subject, target) != (edge.subject, edge.target):
                edge = replace(edge, subject=subject, target=target, internal_edge_id=InternalEdgeId(
                    "edge:" + sha256((edge.internal_edge_id.value + digest).encode()).hexdigest()))
            edges.append(edge)
        selected.append(replace(portfolio, internal_portfolio_id=identifier, records=records, edges=tuple(edges)))
    return StepPortfolioResult(step_index=view.step_index, executions=view.executions,
                               materialized_portfolios=tuple(selected))


def normalize_execution(
    execution: ExecutionResult,
    *,
    validate_semantic_model: bool = True,
    diagnostics: list[str] | None = None,
) -> tuple[Portfolio, ...]:
    """Normalize exactly one physical result using the authoritative builder.

    Validation defaults on because orchestration is a production boundary from
    physical provider data into the canonical semantic model. This helper has no
    orchestration plan context, so it deliberately performs no residual pruning.
    """

    return build_portfolios_from_execution(
        execution, validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
    )


def normalize_step_execution(
    result: StepExecutionResult,
    *,
    validate_semantic_model: bool = True,
) -> StepPortfolioResult:
    """Normalize a completed Step result without endpoint-plan strategy context.

    This standalone helper remains a pure normalization bridge. Workflow-level
    normalization has the aligned EndpointPlans needed to apply residual semantic
    predicates safely.
    """

    return StepPortfolioResult(
        step_index=result.step_index,
        executions=tuple(
            ExecutionPortfolioResult(
                execution_id=execution.internal_execution_id.value,
                portfolios=normalize_execution(
                    execution,
                    validate_semantic_model=validate_semantic_model,
                ),
            )
            for execution in result.executions
        ),
    )


def _plan_at(run: WorkflowRun, reference: EndpointPlanRef) -> EndpointPlan:
    try:
        step_run = run.steps[reference.step_index]
        return step_run.endpoint_plans[reference.plan_index]
    except IndexError as error:
        raise WorkflowNormalizationAlignmentError(
            "execution reuse references an unavailable endpoint plan "
            f"({reference.step_index}, {reference.plan_index})"
        ) from error


def _execution_plan_indexes(
    step_run: StepRun, step_result: StepExecutionResult
) -> tuple[int, ...]:
    """Return endpoint-plan indexes corresponding to successful executions.

    Older/dense results may omit explicit index metadata; equal plan/result counts
    retain their historical positional meaning. Sparse results must provide the
    explicit indexes recorded by runtime execution.
    """

    if step_run.execution_plan_indexes:
        if len(step_run.execution_plan_indexes) != len(step_result.executions):
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} execution-plan index count does "
                "not match execution result count"
            )
        return step_run.execution_plan_indexes
    if len(step_run.endpoint_plans) == len(step_result.executions):
        return tuple(range(len(step_result.executions)))
    if not step_result.executions:
        return ()
    raise WorkflowNormalizationAlignmentError(
        f"step_index {step_run.step_index} has sparse execution results without "
        "execution-plan index metadata"
    )


def split_native_filter_results(step_run, result):
    """Keep a folded native filter's receipts separate from retrieved material."""
    native = {index: [] for index, plan in enumerate(step_run.endpoint_plans) if plan.native_filter_text is not None}
    if not native:
        return step_run, result, native
    primary = []
    for index, execution in zip(_execution_plan_indexes(step_run, result), result.executions):
        if index in native:
            native[index].append(execution)
        else:
            primary.append((index, execution))
    runs = step_run.model_copy(update={"execution_plan_indexes": tuple(index for index, _ in primary)})
    return runs, StepExecutionResult(result.step_index, tuple(execution for _, execution in primary)), native


def apply_folded_native_filters(step_run, native, view, cache, *, validate_semantic_model, diagnostics):
    if not native:
        return view
    matches = {}
    for index, receipts in native.items():
        identities = set()
        for execution in receipts:
            execution_id = execution.internal_execution_id.value
            if execution_id not in cache:
                cache[execution_id] = normalize_execution(
                    execution, validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
                )
            identities.update(summary_object_identity(portfolio) for portfolio in cache[execution_id])
        matches.setdefault(step_run.endpoint_plans[index].origin, []).append(identities)
    retained = []
    for portfolio in view.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is not None and identity[0] in matches and all(identity in group for group in matches[identity[0]]):
            retained.append(portfolio)
    return _filtered_retrieval_view(view, tuple(retained))


def _filtered_retrieval_view(view, portfolios, *, executions=None):
    # Table exports can still resolve a column from material removed by a
    # folded condition, including when a continuation exports an empty result.
    record_types = view.record_types_before_filter
    if len(portfolios) < len(view.portfolios):
        record_types |= portfolio_record_types(view.portfolios)
    return replace(
        view, materialized_portfolios=portfolios, record_types_before_filter=record_types,
        executions=view.executions if executions is None else executions,
    )


def filter_material_view(step, view, run, results, *, graph, registry, cache, diagnostics):
    """Evaluate a folded or native-adjacent local condition on the delivered view."""
    predicate = run.workflow.local_retrieval_condition(view.step_index)
    if predicate is None:
        return view
    if view.pairs is not None:
        from alertissimo.orchestration.matching.pairs import filter_pairs
        return filter_pairs(view, view.step_index, predicate, diagnostics=diagnostics, graph=graph)
    boundary = view.step_index + int(isinstance(step, EnrichStep))
    evidence = _component_empty_evidence(run, results, view.portfolios, boundary, graph, registry)
    evidence.update(_detection_collection_evidence(run, results, view.portfolios,
                                                   boundary, graph, registry, cache))
    material = prune_portfolios(
        view.portfolios, predicate, diagnostics=diagnostics, graph=graph,
        collection_evidence=evidence, record_execution_ids=_record_execution_ids(cache),
        summary_evidence=summary_completion_execution_ids(run.workflow, results, boundary),
    )
    return _filtered_retrieval_view(
        view, material, executions=filter_execution_groups(view, predicate, material),
    )


def _effective_residual(
    run: WorkflowRun,
    step_index: int,
    plan_index: int,
    *,
    visited: frozenset[tuple[int, int]] = frozenset(),
) -> Predicate | None:
    """Combine residuals inherited through execution reuse with this plan's own."""

    key = (step_index, plan_index)
    if key in visited:
        raise WorkflowNormalizationAlignmentError(
            f"execution reuse cycle detected at endpoint plan {key}"
        )
    plan = run.steps[step_index].endpoint_plans[plan_index]
    own = (
        plan.predicate_realization.residual
        if plan.predicate_realization is not None
        else None
    )
    reference = plan.execution_reuse_from
    if reference is None:
        return own
    inherited = _effective_residual(
        run,
        reference.step_index,
        reference.plan_index,
        visited=visited | {key},
    )
    return and_predicates(
        predicate for predicate in (inherited, own) if predicate is not None
    )


def _normalize_planned_execution(
    execution: ExecutionResult,
    residual: Predicate | None,
    normalized_by_execution_id: dict[str, tuple[Portfolio, ...]],
    *,
    validate_semantic_model: bool,
    diagnostics: list[str] | None = None,
) -> ExecutionPortfolioResult:
    """Reuse base normalization for one physical execution, then apply a Step view.

    Coalesced semantic Steps carry the same physical execution ID. Normalizing that
    execution repeatedly would manufacture distinct Portfolio identities for the
    same physical result. The cache therefore owns the base normalized Portfolios;
    residual pruning only selects from that shared tuple and never clones them.
    """

    execution_id = execution.internal_execution_id.value
    portfolios = normalized_by_execution_id.get(execution_id)
    if portfolios is None:
        portfolios = normalize_execution(
            execution,
            validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
        )
        normalized_by_execution_id[execution_id] = portfolios
    if residual is not None:
        portfolios = prune_portfolios(portfolios, residual, diagnostics=diagnostics)
    return ExecutionPortfolioResult(
        execution_id=execution_id,
        portfolios=portfolios,
    )


def _normalize_planned_step(
    result: StepExecutionResult,
    step_run: StepRun,
    run: WorkflowRun,
    normalized_by_execution_id: dict[str, tuple[Portfolio, ...]],
    *,
    validate_semantic_model: bool,
    graph=None,
    diagnostics: list[str] | None = None,
) -> StepPortfolioResult:
    """Normalize successful executions against their owning endpoint plans."""

    step_run, result = active_step_execution(step_run, result)
    plan_indexes = _execution_plan_indexes(step_run, result)
    validate_time_selection_payloads(step_run, result, graph=graph)
    validate_latest_selection_payloads(step_run, result, graph=graph)
    return StepPortfolioResult(
        step_index=result.step_index,
        executions=tuple(
            _normalize_planned_execution(
                execution,
                _effective_residual(
                    run,
                    step_run.step_index,
                    plan_index,
                ),
                normalized_by_execution_id,
                validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
            )
            for plan_index, execution in zip(plan_indexes, result.executions)
        ),
    )


def _materialize_enrichment_view(
    step_run: StepRun,
    own: StepPortfolioResult,
    normalized_steps: list[StepPortfolioResult],
    *, source: StepPortfolioResult | None = None,
    physical_executions: tuple[ExecutionResult, ...] = (),
) -> StepPortfolioResult:
    """Combine inherited semantic material with this Step's newly normalized data.

    ``material_input_from`` is the semantic view this targetless provider enrichment
    extends. Physical EndpointPlan candidate references remain a separate concern
    and continue to determine which object IDs are sent to provider calls. Historical
    source Steps are never mutated.
    """

    reference = step_run.material_input_from
    if reference is None:
        return own
    try:
        source = source if source is not None else normalized_steps[reference.step_index]
    except IndexError as error:
        raise WorkflowNormalizationAlignmentError(
            f"provider step_index {step_run.step_index} references unavailable "
            f"material Step {reference.step_index}"
        ) from error
    if reference.step_index >= step_run.step_index:
        raise WorkflowNormalizationAlignmentError(
            f"provider step_index {step_run.step_index} material input must reference "
            "an earlier Step"
        )
    if source.pairs is not None:
        from alertissimo.orchestration.matching.pairs import enrich_pairs
        return enrich_pairs(source, own)
    # Enrichment extends the selected population, whether calls are fresh or reused.
    # Keep the unscoped physical response in executions for audit purposes.
    survivors = {summary_object_identity(portfolio) for portfolio in source.portfolios} - {None}
    positional = tuple(plan for plan in step_run.endpoint_plans
                       if any(isinstance(path, tuple) and path[:1] == ("candidate",)
                              for path in (plan.parameter_sources or {}).values()))
    positional_incoming = []
    if positional:
        owners = _candidate_position_owners(step_run, physical_executions, source)
        for receipt in own.executions:
            identity = owners.get(receipt.execution_id)
            if identity is None:
                continue  # Other broker recipes in this Step may bind object IDs.
            original = next(p for p in source.portfolios if summary_object_identity(p) == identity)
            summaries = tuple(r for r in original.records if r.semantic_type.startswith("summary@"))
            for portfolio in receipt.portfolios:
                executions = {e.internal_execution_id: e for e in original.executions + portfolio.executions}
                positional_incoming.append(replace(portfolio, records=summaries + portfolio.records,
                    executions=tuple(executions.values())))
    incoming = tuple(portfolio for portfolio in own.portfolios
                     if summary_object_identity(portfolio) in survivors) + tuple(positional_incoming)
    return StepPortfolioResult(
        step_index=own.step_index,
        executions=own.executions,
        materialized_portfolios=consolidate_portfolios(source.portfolios + incoming),
    )


def filter_execution_groups(source, predicate, materialized):
    """Project material selection back onto physical audit groups.

    Collections and composed headlines belong to the material view. Re-evaluating
    either on a partial physical response would make a second, different decision.
    Existing scalar predicates retain their execution-local projection.
    """
    normalized = contains_collection_predicate(predicate) or contains_container_reference(predicate) or any(
        classification_derived_reference(ref) for ref in iter_semantic_references(predicate))
    survivors = {summary_object_identity(p) for p in materialized} - {None}
    surviving_ids = {p.internal_portfolio_id for p in materialized}
    return tuple(
        ExecutionPortfolioResult(
            execution_id=execution.execution_id,
            portfolios=(tuple(p for p in execution.portfolios
                              if summary_object_identity(p) in survivors
                              or p.internal_portfolio_id in surviving_ids)
                        if normalized else prune_portfolios(execution.portfolios, predicate)),
        )
        for execution in source.executions
    )


def _materialized_raw_field(value, path):
    """Inspect receipt data without invoking a deferred client relationship."""
    from collections.abc import Mapping
    from alertissimo.data_layer.runtime.payload_paths import RawFieldMissing

    for key in path.split("."):
        if isinstance(value, Mapping):
            if key not in value:
                raise RawFieldMissing(path)
            value = value[key]
        elif isinstance(value, (list, tuple)) and key.isdigit() and int(key) < len(value):
            value = value[int(key)]
        else:
            try:
                attributes = vars(value)
            except TypeError as error:
                raise RawFieldMissing(path) from error
            if key not in attributes:
                raise RawFieldMissing(path)
            value = attributes[key]
    return value


def _record_execution_ids(normalized_execution_cache):
    """Retain receipt ownership when a collected record has no single payload.

    This index is transient. Existing normalized execution groups provide the
    ownership; neither scientific field presence nor row contents select a route.
    Multiple known owners remain a union of possible declaration surfaces.
    """
    owners = {}
    for execution_id, portfolios in normalized_execution_cache.items():
        for portfolio in portfolios:
            for record in portfolio.records:
                owners.setdefault(record.internal_record_id.value, set()).add(execution_id)
    return {identifier: frozenset(values) for identifier, values in owners.items()}


def _component_empty_evidence(run, results, portfolios, before_step, graph, registry):
    """Reconstruct empty receipts, never completeness of a nonempty history.

    Keys reuse transient collection evidence: (Portfolio ID, qualified array).
    Nothing is persisted, and no empty observation/product record is fabricated.
    Missing/null/malformed arrays and rows omitted by normalization are not empty.
    """
    from alertissimo.data_layer.runtime.payload_paths import RawFieldMissing
    from alertissimo.orchestration.ir.predicates import _collection_paths
    from alertissimo.orchestration.validation import component_output_matches
    if graph is None:
        return {}
    model = _collection_paths()
    def product_key(field):
        product = field.semantic_record_type
        return product + ":" + field.broker if "@" in product and ":" not in product else product
    evidence = {}
    start = 0
    for index, step in enumerate(run.workflow.steps[:before_step]):
        if isinstance(step, RetrievePopulationStep) or isinstance(step, EnrichStep) and step.target is not None:
            start = index
    for index in range(start, min(before_step, len(results))):
        step = run.workflow.steps[index]
        if not isinstance(step, EnrichStep) or not step.required_components:
            continue
        step_run = run.steps[index]
        if step_run.state is not StepRunState.SUCCEEDED:
            continue
        execution_result = results[index]
        indexes = _execution_plan_indexes(step_run, execution_result)
        for component in step.required_components:
            boundaries = model.array_boundaries(component.ontology_path)
            if not boundaries:
                continue
            array = component.model_copy(update={"field_path": boundaries[-1].partition(".")[2]})
            owners = []
            for plan_index, plan in enumerate(step_run.endpoint_plans):
                fields = tuple(f for f in graph.fields_for_endpoint(plan.broker, plan.origin, plan.endpoint)
                               if component_output_matches(step, f, array))
                if fields:
                    owners.append((plan_index, plan, fields))
            if not owners or any(not plan.required for _, plan, _ in owners):
                continue
            for portfolio in portfolios:
                identity = summary_object_identity(portfolio)
                if identity is None:
                    continue
                origin, object_id = identity
                relevant = tuple(owner for owner in owners if owner[1].origin == origin)
                if not relevant:
                    continue
                for _, _, fields in relevant:
                    for field in fields:
                        evidence.pop((portfolio.internal_portfolio_id.value,
                                      product_key(field) + "." + array.field_path), None)
                products = set()
                established = True
                for plan_index, plan, fields in relevant:
                    covered = False
                    for owner, execution in zip(indexes, execution_result.executions):
                        if owner != plan_index:
                            continue
                        targets = tuple(str(value) for value in _bound_target_ids(execution, providers_root=registry.root))
                        if object_id not in targets:
                            continue
                        paths = {field.payload_path for field in fields}
                        # Only a wholly empty returned collection, or an explicit
                        # empty collection in its identity-bound parent, proves this.
                        empty = True
                        for path in paths:
                            if path == "[]":
                                value = execution.payload
                            elif path.startswith("[].") and path.endswith("[]"):
                                # An empty child must belong to this object, not
                                # another root in the same batched response.
                                keys = {field.payload_key for field in fields if field.payload_path == path}
                                definitions = tuple(p for p in graph.payload_capabilities
                                    if (p.broker, p.origin, p.endpoint) == (plan.broker, plan.origin, plan.endpoint)
                                    and p.payload_key in keys)
                                if (not isinstance(execution.payload, (list, tuple))
                                    or {p.payload_key for p in definitions} != keys
                                    or any(p.partition_mode != "root_field" or not p.partition_field for p in definitions)):
                                    empty = False
                                    break
                                try:
                                    identified = tuple((row, tuple(_materialized_raw_field(row, p.partition_field)
                                                       for p in definitions)) for row in execution.payload)
                                    if any(not isinstance(value, (str, int)) or isinstance(value, bool)
                                           for _, values in identified for value in values):
                                        empty = False
                                        break
                                    parents = tuple(row for row, values in identified
                                                    if all(str(value) == object_id for value in values))
                                    if len(parents) != 1:
                                        empty = False
                                        break
                                    value = _materialized_raw_field(parents[0], path[3:-2])
                                except RawFieldMissing:
                                    empty = False
                                    break
                            elif len(targets) == 1 and path.endswith("[]") and not path.startswith("[]."):
                                try:
                                    value = _materialized_raw_field(execution.payload, path[:-2])
                                except RawFieldMissing:
                                    empty = False
                                    break
                            else:
                                empty = False
                                break
                            if not isinstance(value, (tuple, list)) or value:
                                empty = False
                                break
                        if not empty:
                            established = False
                            break
                        covered = True
                        products.update(product_key(f) for f in fields)
                    if not covered:
                        established = False
                    if not established:
                        break
                if established:
                    for product in products:
                        evidence[(portfolio.internal_portfolio_id.value, product + "." + array.field_path)] = (True, frozenset())
    return evidence


def _detection_collection_evidence(run, results, portfolios, before_step, graph, registry, normalized_cache):
    """Audit detection rows against their existing normalized occurrence.

    The provider's material detection proof belongs to an exact endpoint/payload.
    It can cover the same required identity-bound history acquisition without a
    temporal query. Delivery alone, summaries and response lengths cannot close it.
    Single-object and declared root-field partitions retain raw row indices.
    Mixed limit rows are checked but never broaden the proof beyond detections.
    Proof inspection reads materialized fields only, without invoking lazy getters.
    """
    from collections import Counter
    from collections.abc import Mapping
    import math
    from alertissimo.data_layer.runtime.payload_paths import RawFieldMissing
    from alertissimo.orchestration.ir.predicates import _collection_paths

    evidence = {}
    if graph is None:
        return evidence
    active = {record.internal_record_id.value for portfolio in portfolios for record in portfolio.records}
    populations = {summary_object_identity(p) for p in portfolios} - {None}
    declarations = tuple((recipe, recipe.time_selection) for recipe in graph.recipe_capabilities
                         if recipe.time_selection is not None
                         and recipe.time_selection.mode == "detection"
                         and recipe.time_selection.method == "material"
                         and recipe.time_selection.complete and recipe.time_selection.time_scale == "utc")

    def signature(fields):
        flags = tuple((key.split(".")[1], value) for key, value in fields.items()
                      if key.startswith("photometry.") and key.endswith(".upper_limit") and len(key.split(".")) == 3)
        time = fields.get("time.mjd")
        if (len(flags) != 1 or type(flags[0][1]) is not bool
            or type(time) not in (int, float) or not math.isfinite(time)):
            return None
        return time, flags[0][0], flags[0][1]

    def record_proof(owner, path, collection, bands, call, payload):
        key = (owner, path, "detections")
        evidence[key] = (True, frozenset(bands))
        prefix = collection + "."
        mapped = tuple(field for field in call.outputs if field.semantic_path.startswith(prefix))
        # A shared alert-row payload may contain limits as well as detections.
        # Only a split payload whose status branches are independently mapped
        # can use mapping ownership to prove that a whole branch is detection-only.
        flags = {field.payload_key for field in mapped if field.semantic_path.endswith(".upper_limit")}
        if payload not in flags or len(flags) < 2:
            return
        by_payload = {True: set(), False: set()}
        for field in mapped:
            parts = field.semantic_path[len(prefix):].split(".")
            by_payload[field.payload_key == payload].update(
                ".".join(parts[:depth]) for depth in range(1, len(parts) + 1)
            )
        for branch in by_payload[True] - by_payload[False]:
            for band in bands:
                evidence[(*key, branch.replace("{band}", band))] = evidence[key]

    for index, result in enumerate(results[:before_step]):
        step_run = run.steps[index]
        if step_run.state is not StepRunState.SUCCEEDED:
            continue
        indexes = _execution_plan_indexes(step_run, result)
        for owner, execution in zip(indexes, result.executions):
            plan = step_run.endpoint_plans[owner]
            if not plan.required:
                continue
            endpoint = next(e for e in graph.endpoint_capabilities
                            if (e.broker, e.origin, e.endpoint) == (plan.broker, plan.origin, plan.endpoint))
            if endpoint.supports_projection:
                continue
            targets = tuple(str(value) for value in _bound_target_ids(execution, providers_root=registry.root))
            if not targets:
                continue
            for recipe, proof in declarations:
                call = recipe.calls[proof.call_index]
                if (recipe.broker, recipe.origin, call.endpoint) != (plan.broker, plan.origin, plan.endpoint):
                    continue
                definition = next((p for p in graph.payload_capabilities
                                   if (p.broker, p.origin, p.endpoint, p.payload_key)
                                   == (plan.broker, plan.origin, plan.endpoint, proof.payload)), None)
                if definition is None or not definition.path.endswith("[]"):
                    continue
                try:
                    if definition.partition_mode == "single" and len(targets) == 1:
                        parents = ((targets[0], execution.payload),)
                        child_path = definition.path[:-2]
                    elif (definition.partition_mode == "root_field" and definition.partition_field
                          and definition.path.startswith("[].")
                          and isinstance(execution.payload, (list, tuple))):
                        identified = tuple((_materialized_raw_field(parent, definition.partition_field), parent)
                                           for parent in execution.payload)
                        if any(not isinstance(oid, (str, int)) or isinstance(oid, bool) or str(oid) == ""
                               for oid, _ in identified):
                            continue
                        parents = tuple((str(oid), parent) for oid, parent in identified)
                        if len({oid for oid, _ in parents}) != len(parents) or {oid for oid, _ in parents} != set(targets):
                            continue
                        child_path = definition.path[3:-2]
                    else:
                        continue
                    raw_by_id = {}
                    offset = 0
                    for oid, parent in parents:
                        raw = _materialized_raw_field(parent, child_path)
                        if (not isinstance(raw, (list, tuple))
                            or any(not isinstance(row, Mapping) and not hasattr(row, "__dict__") for row in raw)):
                            raise RawFieldMissing(child_path)
                        raw_by_id[oid] = (raw, list(range(offset, offset + len(raw))))
                        offset += len(raw)
                except RawFieldMissing:
                    continue
                # Empty histories normalize to no product record. Preserve a
                # scoped receipt on the existing candidate, without fabricating one.
                for object_id, (raw, _) in raw_by_id.items():
                    if raw:
                        continue
                    for portfolio in portfolios:
                        if summary_object_identity(portfolio) == (plan.origin, object_id):
                            for collection, bands in call.delivered_bands:
                                record_proof(portfolio.internal_portfolio_id.value, collection, collection,
                                             bands, call, proof.payload)
                for portfolio in normalized_cache.get(execution.internal_execution_id.value, ()):
                    identity = summary_object_identity(portfolio)
                    if identity not in populations or identity[0] != plan.origin or identity[1] not in raw_by_id:
                        continue
                    object_id = identity[1]
                    raw, row_indexes = raw_by_id[object_id]
                    measurements = tuple(record for record in portfolio.records
                        if record.semantic_type == f"measurement@{plan.origin}:{plan.broker}"
                        and record.internal_source is not None
                        and record.internal_source.internal_execution_id == execution.internal_execution_id
                        and record.internal_source.payload_key == proof.payload)
                    if (len(measurements) != len(raw)
                        or sorted(r.internal_source.payload_index for r in measurements
                                  if r.internal_source.payload_index is not None) != row_indexes):
                        continue
                    if any(record.get("identity.object_id") is not None
                           and str(record.get("identity.object_id")) != object_id for record in measurements):
                        continue
                    expected = tuple(signature(record.fields) for record in measurements)
                    if any(item is None for item in expected):
                        continue
                    for collection, bands in call.delivered_bands:
                        product, _, path = collection.partition(".")
                        domain = _collection_paths().parameter_domain(collection + ".photometry.{band}", plan.origin)
                        if domain is None or any(item[1] not in domain for item in expected):
                            continue
                        mapped = tuple(field for field in call.outputs if field.payload_key == proof.payload
                                       and field.semantic_path.startswith(collection + "."))
                        # Compare every declared point field, not just row counts
                        # or times: equal-time duplicates must not hide a lost row.
                        if not mapped or any(not any(
                            other.semantic_record_type == f"measurement@{plan.origin}:{plan.broker}"
                            and other.relative_field_path == field.relative_field_path[len(path) + 1:]
                            and other.raw_ref == field.raw_ref for other in call.outputs) for field in mapped):
                            continue
                        relative = {field.relative_field_path[len(path) + 1:] for field in mapped
                                    if not field.relative_field_path.endswith("{band}")}

                        def projected(fields, band):
                            paths = {field.replace("{band}", band) for field in relative}
                            return tuple(sorted((key, value) for key, value in fields.items() if key in paths))

                        records = tuple(r for r in portfolio.records if r.semantic_type == product and path in r.fields)
                        if len(records) != 1:
                            continue
                        record = records[0]
                        if record.internal_record_id.value not in active:
                            continue
                        points = record.fields[path]
                        if not isinstance(points, (tuple, list)) or any(not isinstance(p, Mapping) for p in points):
                            continue
                        actual = tuple(signature(point) for point in points)
                        if any(item is None or item[1] not in domain for item in actual):
                            continue
                        if Counter(item for item in actual if item[2] is False) != Counter(item for item in expected if item[2] is False):
                            continue
                        try:
                            expected_fields = Counter(projected(record.fields, item[1])
                                                      for record, item in zip(measurements, expected) if item[2] is False)
                            actual_fields = Counter(projected(point, item[1])
                                                    for point, item in zip(points, actual) if item[2] is False)
                        except TypeError:
                            continue  # Opaque/nonscalar mapped values cannot prove row equivalence.
                        if actual_fields != expected_fields:
                            continue
                        record_proof(record.internal_record_id.value, path, collection, bands, call, proof.payload)
    return evidence


def _filter_candidate_view(
    step: PruneStep,
    step_run: StepRun,
    normalized_steps: list[StepPortfolioResult],
    *, diagnostics: list[str] | None = None,
    collection_evidence=None, graph=None, record_execution_ids=None, summary_evidence=frozenset(),
    skymap_computations=None,
) -> StepPortfolioResult:
    """Apply one local PruneStep to an earlier normalized semantic view.

    ``executions`` retains the historical execution grouping behavior for backward
    compatibility. ``materialized_portfolios`` is authoritative when the source is
    an accumulated semantic snapshot, so filtering never discards inherited evidence
    needed by later local or provider Steps.
    """

    reference = step_run.candidate_input_from
    if reference is None:
        raise WorkflowNormalizationAlignmentError(
            f"filter step_index {step_run.step_index} has no candidate input reference"
        )
    try:
        source = normalized_steps[reference.step_index]
    except IndexError as error:
        raise WorkflowNormalizationAlignmentError(
            f"filter step_index {step_run.step_index} references unavailable "
            f"candidate Step {reference.step_index}"
        ) from error

    if source.pairs is not None:
        from alertissimo.orchestration.matching.pairs import filter_pairs
        return filter_pairs(source, step_run.step_index, step.where, reference_time=step_run.time_reference,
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
        step_index=step_run.step_index,
        executions=executions,
        materialized_portfolios=materialized,
    )


def _executions_for_plan(
    step_run: StepRun,
    step_result: StepExecutionResult,
    plan_index: int,
) -> tuple[ExecutionResult, ...]:
    plan_indexes = _execution_plan_indexes(step_run, step_result)
    executions = tuple(execution for owner, execution in zip(plan_indexes, step_result.executions)
                       if owner == plan_index)
    if not executions:
        raise WorkflowNormalizationAlignmentError(
            "execution reuse references an endpoint plan with no successful execution "
            f"({step_run.step_index}, {plan_index})"
        )
    return executions


def _validate_reuse_alignment(
    result: WorkflowExecutionResult,
    *,
    step_index: int,
    plan_index: int,
    plan: EndpointPlan,
) -> None:
    reference = plan.execution_reuse_from
    if reference is None:
        return
    if reference.step_index >= step_index:
        raise WorkflowNormalizationAlignmentError(
            f"step_index {step_index} plan {plan_index} reuses a non-earlier Step"
        )
    owner_plan = _plan_at(result.run, reference)
    owner_step_run = result.run.steps[reference.step_index]
    owner_step_result = result.steps[reference.step_index]
    owner_step_run, owner_step_result = active_step_execution(owner_step_run, owner_step_result)
    owner_executions = _executions_for_plan(
        owner_step_run, owner_step_result, reference.plan_index
    )
    consumer_run, consumer_result = active_step_execution(result.run.steps[step_index], result.steps[step_index])
    consumer_executions = _executions_for_plan(consumer_run, consumer_result, plan_index)

    if (
        owner_plan.broker,
        owner_plan.origin,
        owner_plan.endpoint,
    ) != (
        plan.broker,
        plan.origin,
        plan.endpoint,
    ):
        raise WorkflowNormalizationAlignmentError(
            "reused endpoint plan does not match owner endpoint identity"
        )
    if (
        tuple(item.internal_execution_id.value for item in owner_executions)
        != tuple(item.internal_execution_id.value for item in consumer_executions)
    ):
        raise WorkflowNormalizationAlignmentError(
            f"step_index {step_index} plan {plan_index} does not carry the "
            "ordered execution IDs of its declared reuse owner"
        )


def _validate_workflow_alignment(result: WorkflowExecutionResult, *, allow_partial_evidence=False) -> None:
    run = result.run
    if len(result.steps) != len(run.steps):
        raise WorkflowNormalizationAlignmentError(
            "execution Step result count does not match WorkflowRun StepRun count "
            f"({len(result.steps)} != {len(run.steps)})"
        )

    for position, (step_run, step_result) in enumerate(zip(run.steps, result.steps)):
        if step_result.step_index != step_run.step_index:
            raise WorkflowNormalizationAlignmentError(
                f"execution Step result at position {position} has step_index "
                f"{step_result.step_index}; expected {step_run.step_index}"
            )

        step = run.step_at(step_run.step_index)
        if isinstance(step, DeriveStep):
            if step_run.state is not StepRunState.PLANNED:
                raise WorkflowNormalizationAlignmentError(
                    f"derive step_index {step_run.step_index} is {step_run.state.value}; "
                    "it must remain planned until post-normalization derivation"
                )
            reference = step_run.material_input_from
            if reference is None or reference.step_index >= step_run.step_index:
                raise WorkflowNormalizationAlignmentError(
                    f"derive step_index {step_run.step_index} must reference an earlier "
                    "material Step"
                )
            if (
                step_run.endpoint_plans
                or step_run.candidate_input_from is not None
                or step_run.execution_ids
                or step_run.execution_plan_indexes
                or step_run.vacuous_plan_indexes
                or step_result.executions
            ):
                raise WorkflowNormalizationAlignmentError(
                    f"derive step_index {step_run.step_index} must have one earlier "
                    "material input but no physical endpoint plans, candidate input, "
                    "execution IDs, execution-plan indexes, vacuous-plan indexes, or "
                    "execution results"
                )
            continue

        if isinstance(step, MatchStep) and not retrieval_sources(step):
            expected_state = StepRunState.SUCCEEDED if step.pairwise else StepRunState.PLANNED
            if step_run.state is not expected_state:
                raise WorkflowNormalizationAlignmentError(
                    f"match step_index {step_run.step_index} is {step_run.state.value}; "
                    f"expected {expected_state.value} for local matching"
                )
            reference = step_run.candidate_input_from
            if reference is None or reference.step_index >= step_run.step_index:
                raise WorkflowNormalizationAlignmentError(
                    f"match step_index {step_run.step_index} must reference an earlier "
                    "candidate/material Step"
                )
            if (
                step_run.material_input_from is not None
                or step_run.endpoint_plans
                or step_run.execution_ids
                or step_run.execution_plan_indexes
                or step_run.vacuous_plan_indexes
                or step_result.executions
            ):
                raise WorkflowNormalizationAlignmentError(
                    f"match step_index {step_run.step_index} must have no material "
                    "input, physical endpoint plans, execution IDs, execution-plan "
                    "indexes, vacuous-plan indexes, or execution results"
                )
            continue

        if isinstance(step, PruneStep) and step.native_query is None:
            if step_run.state is not StepRunState.SUCCEEDED:
                raise WorkflowNormalizationAlignmentError(
                    f"filter step_index {step_run.step_index} is {step_run.state.value}; "
                    "it must be succeeded before workflow normalization"
                )
            if step_run.candidate_input_from is None:
                raise WorkflowNormalizationAlignmentError(
                    f"filter step_index {step_run.step_index} has no candidate input"
                )
            if (
                step_run.material_input_from is not None
                or step_run.endpoint_plans
                or step_run.execution_ids
                or step_run.execution_plan_indexes
                or step_run.vacuous_plan_indexes
                or step_result.executions
            ):
                raise WorkflowNormalizationAlignmentError(
                    f"filter step_index {step_run.step_index} must have no material "
                    "input, physical endpoint plans, execution IDs, execution-plan "
                    "indexes, vacuous-plan indexes, or execution results"
                )
            continue

        if step_run.candidate_input_from is not None and not (isinstance(step, MatchStep) and retrieval_sources(step)):
            raise WorkflowNormalizationAlignmentError(
                f"provider step_index {step_run.step_index} must not carry a StepRun "
                "candidate input; candidate IDs belong on EndpointPlans"
            )
        if step_run.material_input_from is not None:
            reference = step_run.material_input_from
            if reference.step_index >= step_run.step_index:
                raise WorkflowNormalizationAlignmentError(
                    f"provider step_index {step_run.step_index} material input must "
                    "reference an earlier Step"
                )
        if step_run.state is not StepRunState.SUCCEEDED:
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} is {step_run.state.value}; "
                "workflow normalization requires succeeded state"
            )

        if (
            not step_run.execution_plan_indexes
            and step_result.executions
            and len(step_run.endpoint_plans) != len(step_result.executions)
        ):
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} endpoint plan count does not "
                "match execution result count "
                f"({len(step_run.endpoint_plans)} != {len(step_result.executions)})"
            )

        plan_indexes = _execution_plan_indexes(step_run, step_result)
        invalid_vacuous = tuple(
            index
            for index in step_run.vacuous_plan_indexes
            if index < 0 or index >= len(step_run.endpoint_plans)
        )
        if invalid_vacuous:
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} vacuous endpoint plan indexes "
                f"reference unknown plans {invalid_vacuous}"
            )
        non_candidate_vacuous = tuple(
            index
            for index in step_run.vacuous_plan_indexes
            if step_run.endpoint_plans[index].candidate_input_from is None
            and step_run.endpoint_plans[index].candidate_input_from_plan is None
        )
        if non_candidate_vacuous:
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} vacuous endpoint plan indexes "
                f"must be candidate-dependent {non_candidate_vacuous}"
            )

        overlap = tuple(
            sorted(set(step_run.active_execution_plan_indexes) & set(step_run.vacuous_plan_indexes))
        )
        if overlap:
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} endpoint plan indexes {overlap} "
                "cannot be both executed and vacuous"
            )

        walk = result.run.steps[0].latest_walk
        root = result.run.workflow.steps[0]
        empty_walk_prefix = (
            walk is not None and walk.status == "budget_exhausted" and walk.cutoff is None
            and is_search(root) and root.recency is not None
            and step_run.step_index <= (root.recency.after or 0)
        )
        missing_plan_indexes = set(range(len(step_run.endpoint_plans))) - set(step_run.active_execution_plan_indexes)
        missing_required = tuple(
            index
            for index in sorted(missing_plan_indexes)
            if step_run.endpoint_plans[index].required
            and not empty_walk_prefix
            and index not in step_run.vacuous_plan_indexes
            and not (allow_partial_evidence and isinstance(step, EnrichStep) and step.evidence_for is not None)
            and not (step.op == "get_summary" and step.evidence_for is not None and any(
                warning.startswith(
                    f"evidence_unavailable: {step_run.endpoint_plans[index].origin}/"
                    f"{step_run.endpoint_plans[index].broker}/get_summary for Filter "
                ) for warning in step_run.warnings
            ))
            and not (step_run.endpoint_plans[index].discovery_evidence_from
                     and any(warning.startswith("evidence_topup_budget:") for warning in step_run.warnings))
        )
        if missing_required:
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} is missing successful execution "
                f"results for required endpoint plan indexes {missing_required}"
            )

        validated_reuse = set()
        for execution_position, (plan_index, execution) in enumerate(
            zip(plan_indexes, step_result.executions)
        ):
            plan = step_run.endpoint_plans[plan_index]
            provenance = execution.execution_provenance
            planned_identity = (plan.broker, plan.origin, plan.endpoint)
            actual_identity = (
                provenance.broker,
                provenance.origin,
                provenance.endpoint,
            )
            if planned_identity != actual_identity:
                raise WorkflowNormalizationAlignmentError(
                    f"step_index {step_run.step_index} execution position "
                    f"{execution_position} endpoint identity does not align: "
                    f"planned broker={plan.broker}, origin={plan.origin}, "
                    f"endpoint={plan.endpoint}; actual broker={provenance.broker}, "
                    f"origin={provenance.origin}, endpoint={provenance.endpoint}"
                )
            if plan_index not in validated_reuse:
                _validate_reuse_alignment(
                    result,
                    step_index=step_run.step_index,
                    plan_index=plan_index,
                    plan=plan,
                )
                validated_reuse.add(plan_index)
        actual_ids = tuple(
            execution.internal_execution_id.value
            for execution in step_result.executions
        )
        if actual_ids != step_run.execution_ids:
            raise WorkflowNormalizationAlignmentError(
                f"step_index {step_run.step_index} execution IDs do not align in "
                f"order (StepRun has {step_run.execution_ids}, results have {actual_ids})"
            )


def normalize_workflow_execution(
    result: WorkflowExecutionResult,
    *,
    validate_semantic_model: bool = True,
    normalized_execution_cache: dict[str, tuple[Portfolio, ...]] | None = None,
    preserved_steps: tuple[StepPortfolioResult, ...] = (),
    graph=None,
    registry=None,
    _allow_partial_evidence: bool = False,
) -> WorkflowPortfolioResult:
    """Normalize physical executions once, then expose Step-specific semantic views.

    A reused execution inherits the residual predicate of its physical owner, so a
    later semantic enrichment cannot resurrect candidates already pruned from the
    candidate-search result. Targetless provider enrichment keeps its own physical
    executions occurrence-local while materializing an immutable semantic snapshot
    that combines the preceding material view with newly normalized evidence.
    FilterSteps select from an earlier normalized Step view without manufacturing
    physical provenance. DeriveStep and MatchStep occurrences retain empty normalized
    outputs until the ordered local semantic phase runs; Derive's planned material
    reference already records which immutable earlier snapshot it will transform.
    Supplementary physical plans that failed remain visible as runtime warnings;
    candidate-dependent vacuous plans remain proven by runtime metadata.

    ``normalized_execution_cache`` may carry base, unpruned normalization already
    produced earlier in the same staged workflow invocation. Reusing that tuple is
    essential for one-shot provider iterators and also preserves stable internal
    Portfolio identities. Residual predicates remain Step-specific views and are
    never stored back as the base normalization.
    """

    from alertissimo.orchestration.derivation.derive import apply_cone_separation
    from alertissimo.orchestration.matching.pairs import forced_measurement_payloads

    _validate_workflow_alignment(result, allow_partial_evidence=_allow_partial_evidence)
    # Graph-backed evidence helpers also need the registry for raw payload and
    # identity declarations, including scalar headline replay without components.
    binds_extrema = any(isinstance(step, MatchStep) and step.binds_measurement_extremum
                        for step in result.run.workflow.steps)
    if graph is not None or binds_extrema or any(plan.time_selection is not None or plan.latest_selection is not None
                               for step_run in result.run.steps for plan in step_run.endpoint_plans) or any((isinstance(step, EnrichStep) and step.required_components)
                               or contains_collection_predicate(step.condition)
                               for step in result.run.workflow.steps):
        registry = registry or EndpointRegistry()
        if graph is None:
            from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
            graph = build_capability_graph(registry.root)
    forced_payloads = forced_measurement_payloads(graph) if binds_extrema else frozenset()
    normalized_by_execution_id = (
        normalized_execution_cache
        if normalized_execution_cache is not None
        else {}
    )
    normalized_steps: list[StepPortfolioResult] = []
    updated_steps = list(result.run.steps)
    for step_run, step_result in zip(result.run.steps, result.steps):
        if step_run.step_index < len(preserved_steps):
            normalized_steps.append(preserved_steps[step_run.step_index])
            continue
        step = result.run.step_at(step_run.step_index)
        if isinstance(step, RecencyStep) or step_run.step_index in result.run.workflow.counterpart_populations():
            source = (normalized_steps[step_run.material_input_from.step_index]
                      if step_run.material_input_from is not None else None)
            normalized_steps.append(StepPortfolioResult(
                step_index=step_run.step_index, executions=(), materialized_portfolios=source.portfolios if source else (),
            ))
            continue
        if isinstance(step, MatchStep) and step.pairwise:
            from alertissimo.orchestration.matching.pairs import match_named_portfolios

            own = (normalize_step_execution(step_result, validate_semantic_model=validate_semantic_model)
                   if retrieval_sources(step) else None)
            computations = dict.fromkeys(step_run.skymap_computations)
            view = match_named_portfolios(result.run.workflow, step_run.step_index, normalized_steps,
                                          forced_payloads=forced_payloads, probed=own,
                                          reference_time=step_run.time_reference, skymap_computations=computations)
            if computations:
                updated_steps[step_run.step_index] = step_run.model_copy(update={
                    "skymap_computations": tuple(computations),
                })
            if step_run.pair_members is not None and tuple(pair.receipt() for pair in view.pairs) != step_run.pair_members:
                raise WorkflowNormalizationAlignmentError("named match pairs do not match the recorded membership")
            normalized_steps.append(view)
            continue
        if isinstance(step, MatchStep) and retrieval_sources(step):
            from alertissimo.orchestration.matching import match_step_portfolios
            own = normalize_step_execution(step_result, validate_semantic_model=validate_semantic_model)
            source = normalized_steps[step_run.candidate_input_from.step_index]
            normalized_steps.append(match_step_portfolios(
                step, source, step_index=step_run.step_index, counterparts=own,
            ))
            continue
        if isinstance(step, DeriveStep):
            from alertissimo.orchestration.derivation.derive import derivation_broker_order, derive_step_portfolios
            source = normalized_steps[step_run.material_input_from.step_index]
            derived = derive_step_portfolios(
                step, source, step_index=step_run.step_index, reference_time=step_run.time_reference,
                broker_order=derivation_broker_order(result.run.workflow, step_run.step_index),
            )
            normalized_steps.append(apply_deferred_search_selection(
                result.run.workflow, derived, dict(enumerate(normalized_steps)), result.run.steps,
            ))
            continue
        if isinstance(step, MatchStep):
            normalized_steps.append(
                normalize_step_execution(
                    step_result,
                    validate_semantic_model=validate_semantic_model,
                )
            )
            continue
        if isinstance(step, PruneStep) and step.native_query is None:
            diagnostics: list[str] = []
            source = normalized_steps[step_run.candidate_input_from.step_index]
            evidence = _component_empty_evidence(result.run, result.steps, source.portfolios,
                                                  step_run.step_index, graph, registry)
            evidence.update(_detection_collection_evidence(
                result.run, result.steps, source.portfolios, step_run.step_index, graph, registry,
                normalized_by_execution_id,
            ))
            computations = dict.fromkeys(step_run.skymap_computations)
            view = _filter_candidate_view(step, step_run, normalized_steps, diagnostics=diagnostics,
                                          collection_evidence=evidence, graph=graph,
                                          skymap_computations=computations,
                                          summary_evidence=summary_completion_execution_ids(
                                              result.run.workflow, result.steps, step_run.step_index),
                                          record_execution_ids=(_record_execution_ids(normalized_by_execution_id)
                                              if contains_collection_predicate(step.condition) else None))
            if diagnostics or computations:
                updated_steps[step_run.step_index] = step_run.model_copy(update={
                    "skymap_computations": tuple(computations),
                    "warnings": step_run.warnings + tuple(
                        message for message in diagnostics if message not in step_run.warnings),
                })
            normalized_steps.append(
                apply_deferred_search_selection(
                    result.run.workflow, view,
                    {item.step_index: item for item in normalized_steps}, result.run.steps,
                )
            )
            continue
        diagnostics = []
        primary_run, primary_result, native = split_native_filter_results(step_run, step_result)
        own = _normalize_planned_step(
            primary_result,
            primary_run,
            result.run,
            normalized_by_execution_id,
            graph=graph,
            validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
        )
        if isinstance(step, PruneStep) and step.native_query is not None:
            source = normalized_steps[step_run.material_input_from.step_index]
            selected = filter_material_view(step, native_filter_view(source, own), result.run, result.steps,
                                            graph=graph, registry=registry, cache=normalized_by_execution_id,
                                            diagnostics=diagnostics)
            if diagnostics:
                updated_steps[step_run.step_index] = step_run.model_copy(update={
                    "warnings": step_run.warnings + tuple(
                        message for message in diagnostics if message not in step_run.warnings),
                })
            normalized_steps.append(apply_deferred_search_selection(
                result.run.workflow, selected,
                {item.step_index: item for item in normalized_steps}, result.run.steps,
            ))
            continue
        if is_search(step):
            own = apply_walk_cutoff(step_run, own)
        selected = apply_cone_separation(step, apply_time_selection(step, step_run, own))
        view = apply_classification_selection(step, _materialize_enrichment_view(
            step_run, selected, normalized_steps,
            physical_executions=active_step_execution(step_run, step_result)[1].executions,
        ))
        if isinstance(step, EnrichStep) and step.evidence_for is not None:
            source = normalized_steps[step_run.material_input_from.step_index]
            active_run, active_result = active_step_execution(step_run, step_result)
            unavailable, messages = _initial_evidence_availability(step, active_run, active_result.executions, source,
                                                                 registry or EndpointRegistry(), run=result.run,
                                                                 earlier=normalized_steps, results=result.steps,
                                                                 allow_all_unknown=_allow_partial_evidence, graph=graph)
            if messages:
                current = updated_steps[step_run.step_index]
                updated_steps[step_run.step_index] = current.model_copy(update={
                    "warnings": current.warnings + tuple(message for message in messages if message not in current.warnings),
                })
            view = _prune_unavailable_evidence(view, unavailable)
        if isinstance(step, EnrichStep) or is_lookup(step) or is_search(step) and step.native_query is not None:
            view = filter_material_view(step, view, result.run, result.steps, graph=graph, registry=registry,
                                        cache=normalized_by_execution_id, diagnostics=diagnostics)
        view = apply_folded_native_filters(
            step_run, native, view, normalized_by_execution_id,
            validate_semantic_model=validate_semantic_model, diagnostics=diagnostics,
        )
        if is_search(step) and step.condition is not None:
            # Discovery conditions can also run as per-execution residuals,
            # before the semantic view is assembled.
            residual_inputs = (
                portfolio for group in own.executions
                if len(group.portfolios) < len(normalized_by_execution_id[group.execution_id])
                for portfolio in normalized_by_execution_id[group.execution_id]
            )
            view = replace(view, record_types_before_filter=(
                view.record_types_before_filter | portfolio_record_types(residual_inputs)
            ))
        view = apply_search_selection(step, view, step_run)
        if isinstance(step, EnrichStep):
            view = apply_deferred_search_selection(
                result.run.workflow, view, dict(enumerate(normalized_steps)), result.run.steps,
            )
        if isinstance(step, ConfirmStep) and step_run.material_input_from is not None:
            # Resolve quorum before subsequent Filters consume replayed material,
            # just as staged execution does. Incompatible saved IR is refused on load.
            from alertissimo.orchestration.confirmation.confirm import confirm_step_portfolios, prior_confirmation_evidence
            source = normalized_steps[step_run.material_input_from.step_index]
            view = confirm_step_portfolios(
                step, source, StepPortfolioResult(step_index=step_run.step_index, executions=view.executions),
                step_index=step_run.step_index,
                prior_evidence=prior_confirmation_evidence(
                    result.run, step_run.step_index, normalized_steps, result.steps, registry or EndpointRegistry()),
            )
            view = apply_deferred_search_selection(
                result.run.workflow, view, {index: earlier for index, earlier in enumerate(normalized_steps)}, result.run.steps,
            )
        if diagnostics:
            current = updated_steps[step_run.step_index]
            updated_steps[step_run.step_index] = current.model_copy(update={
                "warnings": current.warnings + tuple(
                    message for message in diagnostics if message not in current.warnings),
            })
        normalized_steps.append(view)

    return WorkflowPortfolioResult(
        run=(result.run if tuple(updated_steps) == result.run.steps else
             result.run.model_copy(update={"steps": tuple(updated_steps)})),
        steps=tuple(normalized_steps),
    )


__all__ = [
    "WorkflowNormalizationAlignmentError",
    "apply_classification_selection",
    "normalize_execution",
    "normalize_step_execution",
    "normalize_workflow_execution",
]
