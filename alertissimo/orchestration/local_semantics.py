"""Finalize post-normalization semantic workflow steps in occurrence order."""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import filters_retrieved_population, is_lookup, is_search, retrieval_sources

from alertissimo.orchestration.confirmation.confirm import confirm_step_portfolios
from alertissimo.orchestration.derivation import derive_step_portfolios
from alertissimo.orchestration.ir.steps import (
    ConfirmStep,
    DeriveStep,
    ExportStep,
    PruneStep,
    EnrichStep,
    RecencyStep,
    MatchStep,
    DeriveLightcurveStep,
    NotifyStep,
)
from alertissimo.orchestration.matching import match_step_portfolios
from alertissimo.orchestration.normalization import (
    StepPortfolioResult,
    WorkflowPortfolioResult,
    consolidate_portfolios,
    summary_object_identity,
    apply_classification_selection,
)
from alertissimo.orchestration.runtime import StepRunState
from alertissimo.orchestration.normalization.selection import apply_deferred_search_selection
from alertissimo.orchestration.normalization.normalize import native_filter_view


class LocalSemanticExecutionError(ValueError):
    """Raised when a local semantic Step cannot consume its declared prior view."""


def _mark_succeeded(run, step_index: int):
    step_run = run.steps[step_index].model_copy(
        update={"state": StepRunState.SUCCEEDED, "execution_ids": (), "error": None}
    )
    steps = list(run.steps)
    steps[step_index] = step_run
    return run.model_copy(update={"steps": tuple(steps)})


def _apply_derivation(
    step: DeriveStep,
    *,
    step_index: int,
    step_run,
    steps: list[StepPortfolioResult],
) -> None:
    """Materialize Derive's own immutable semantic output from its declared input."""

    reference = step_run.material_input_from
    if reference is None or reference.step_index >= step_index:
        raise LocalSemanticExecutionError(
            f"derive step_index {step_index} must reference an earlier material Step"
        )
    try:
        source = steps[reference.step_index]
    except IndexError as exc:
        raise LocalSemanticExecutionError(
            f"derive step_index {step_index} references unavailable material Step "
            f"{reference.step_index}"
        ) from exc
    steps[step_index] = derive_step_portfolios(
        step,
        source,
        step_index=step_index,
        reference_time=step_run.time_reference,
    )


def _rematerialize_provider_step(
    *,
    step_index: int,
    step_run,
    steps: list[StepPortfolioResult],
) -> None:
    """Rebuild one provider Step snapshot from its now-finalized semantic input."""

    if (any(plan.discovery_evidence_from for plan in step_run.endpoint_plans)
        and steps[step_index].materialized_portfolios is not None):
        # Initial evidence was already composed and masked from its receipts by
        # normalization; rebuilding it from partial calls would erase unknowns.
        return
    reference = step_run.material_input_from
    if reference is None or not step_run.endpoint_plans:
        return
    if reference.step_index >= step_index:
        raise LocalSemanticExecutionError(
            f"provider step_index {step_index} material input must reference an earlier Step"
        )
    try:
        source = steps[reference.step_index]
    except IndexError as exc:
        raise LocalSemanticExecutionError(
            f"provider step_index {step_index} references unavailable material Step "
            f"{reference.step_index}"
        ) from exc
    current = steps[step_index]
    own = StepPortfolioResult(
        step_index=step_index,
        executions=current.executions,
    )
    if any(isinstance(path, tuple) and path[:1] == ("candidate",)
           for plan in step_run.endpoint_plans for path in (plan.parameter_sources or {}).values()):
        # Normalization already attached positional receipts, including empty
        # calls, to their owners. Preserve that alignment as the source narrows.
        surviving = {summary_object_identity(p) for p in source.portfolios} - {None}
        steps[step_index] = StepPortfolioResult(
            step_index=step_index, executions=current.executions,
            materialized_portfolios=consolidate_portfolios(source.portfolios + tuple(
                p for p in current.portfolios if summary_object_identity(p) in surviving)),
        )
        return
    # The finalized source owns candidate membership for fresh calls as well as
    # reused calls. Execution evidence remains complete and occurrence-local.
    surviving = {summary_object_identity(portfolio) for portfolio in source.portfolios} - {None}
    incoming = tuple(
        portfolio for portfolio in own.portfolios
        if summary_object_identity(portfolio) in surviving
    )
    steps[step_index] = StepPortfolioResult(
        step_index=step_index,
        executions=current.executions,
        materialized_portfolios=consolidate_portfolios(
            source.portfolios + incoming
        ),
    )


def _apply_confirmation(
    step: ConfirmStep,
    *,
    step_index: int,
    step_run,
    steps: list[StepPortfolioResult],
) -> None:
    """Apply quorum to Confirm's own provider evidence without losing audit ownership."""

    if (any(plan.discovery_evidence_from for plan in step_run.endpoint_plans)
        and steps[step_index].materialized_portfolios is not None):
        # The receipt-aware normalization owner has already resolved this quorum.
        return
    reference = step_run.material_input_from
    if reference is None or reference.step_index >= step_index:
        raise LocalSemanticExecutionError(
            f"confirm step_index {step_index} must reference an earlier material Step"
        )
    try:
        source = steps[reference.step_index]
    except IndexError as exc:
        raise LocalSemanticExecutionError(
            f"confirm step_index {step_index} references unavailable material Step "
            f"{reference.step_index}"
        ) from exc
    current = steps[step_index]
    own = StepPortfolioResult(step_index=step_index, executions=current.executions)
    steps[step_index] = confirm_step_portfolios(
        step,
        source,
        own,
        step_index=step_index,
    )


def finalize_local_semantics(
    result: WorkflowPortfolioResult,
    *, preserved_step_count: int = 0,
) -> WorkflowPortfolioResult:
    """Finalize local operations and semantic material lineage in workflow order.

    Filter and local-only Match remain execution-free candidate operations.
    External Match owns cone-acquisition receipts before local positional matching. Derive is an
    execution-free material transform that owns a new occurrence-aligned Portfolio
    snapshot while leaving its input Step unchanged. Confirm is a hybrid semantic
    Step: its real provider executions are already normalized, then the local
    distinct-broker quorum determines its occurrence-aligned surviving Portfolio
    view. Later provider Steps inherit whichever finalized material Step precedes
    them through explicit material lineage.
    """

    steps = list(result.steps)
    run = result.run

    for step_index, step in enumerate(run.workflow.steps):
        step_run = run.steps[step_index]
        if step_index < preserved_step_count:
            if isinstance(step, (DeriveStep, MatchStep)):
                run = _mark_succeeded(run, step_index)
            continue

        if isinstance(step, ConfirmStep):
            if step_run.state is not StepRunState.SUCCEEDED:
                raise LocalSemanticExecutionError(
                    f"confirm step_index {step_index} must finish provider execution before quorum"
                )
            _apply_confirmation(
                step,
                step_index=step_index,
                step_run=step_run,
                steps=steps,
            )
            steps[step_index] = apply_deferred_search_selection(
                run.workflow, steps[step_index],
                {index: view for index, view in enumerate(steps[:step_index])}, run.steps,
            )
            continue

        if isinstance(step, DeriveStep) and steps[step_index].materialized_portfolios is not None:
            run = _mark_succeeded(run, step_index)
            continue

        if isinstance(step, (ExportStep, NotifyStep)):
            reference = step_run.material_input_from
            if reference is None or reference.step_index >= step_index:
                raise LocalSemanticExecutionError(f"{step.op} step_index {step_index} requires earlier material")
            source = steps[reference.step_index]
            steps[step_index] = StepPortfolioResult(
                step_index=step_index, executions=(), materialized_portfolios=source.portfolios, pairs=source.pairs,
            )
            continue

        if steps[step_index].pairs is not None:
            continue  # The receipt-aware stage has already materialized named pairs.

        if isinstance(step, MatchStep) and retrieval_sources(step) and steps[step_index].materialized_portfolios is not None:
            continue  # Receipt-aware normalization resolves this before downstream Filters.

        if isinstance(step, PruneStep) and step.native_query is not None:
            if step.condition is not None:
                continue  # Normalization has already applied both conditions to the same view.
            source = steps[step_run.material_input_from.step_index]
            own = StepPortfolioResult(step_index=step_index, executions=steps[step_index].executions)
            steps[step_index] = apply_deferred_search_selection(
                run.workflow, native_filter_view(source, own),
                {index: view for index, view in enumerate(steps[:step_index])}, run.steps,
            )
            continue

        if (isinstance(step, RecencyStep) or step_index in run.workflow.counterpart_populations()
            or filters_retrieved_population(step)
            or (is_lookup(step) or isinstance(step, EnrichStep) or is_search(step) and step.native_query is not None)
            and run.workflow.local_retrieval_condition(step_index) is not None):
            continue

        if not isinstance(step, (DeriveStep, MatchStep)):
            _rematerialize_provider_step(
                step_index=step_index,
                step_run=step_run,
                steps=steps,
            )
            steps[step_index] = apply_classification_selection(step, steps[step_index])
            continue

        expected = StepRunState.SUCCEEDED if isinstance(step, MatchStep) and retrieval_sources(step) else StepRunState.PLANNED
        if step_run.state is not expected:
            raise LocalSemanticExecutionError(
                f"local semantic step_index {step_index} must be planned before execution"
            )

        if isinstance(step, DeriveStep):
            _apply_derivation(
                step,
                step_index=step_index,
                step_run=step_run,
                steps=steps,
            )
        else:
            reference = step_run.candidate_input_from
            if reference is None or reference.step_index >= step_index:
                raise LocalSemanticExecutionError(
                    f"match step_index {step_index} must reference an earlier "
                    "candidate/material Step"
                )
            try:
                source = steps[reference.step_index]
            except IndexError as exc:
                raise LocalSemanticExecutionError(
                    f"match step_index {step_index} references unavailable Step "
                    f"{reference.step_index}"
                ) from exc
            steps[step_index] = match_step_portfolios(
                step,
                source,
                step_index=step_index,
                counterparts=steps[step_index] if retrieval_sources(step) else None,
            )

        run = _mark_succeeded(run, step_index)

    return WorkflowPortfolioResult(run=run, steps=tuple(steps))


__all__ = ["LocalSemanticExecutionError", "finalize_local_semantics"]
