"""Synchronous execution control for already planned and bound workflows.

The runtime preserves semantic Step occurrences while allowing an EndpointPlan to
reuse a physical execution already owned by an earlier Step. Reuse is a planner
decision and never collapses WorkflowIR. Required physical plans remain fail-fast;
supplementary plans may fail without failing an otherwise satisfied semantic Step.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import filters_retrieved_population, is_sql_search, retrieval_sources

from dataclasses import dataclass, replace

from alertissimo.data_layer.execution.executor import RegistryEndpointExecutor, EndpointPaginationError, ExecutionPolicyLimitError
from alertissimo.data_layer.execution.policy import ANTARES_SEARCH_RESULT_CEILING, load_execution_policy
from alertissimo.data_layer.execution.models import ExecutionResult
from alertissimo.orchestration.binding.models import (
    BoundEndpointCall,
    StepBindingResult,
)
from alertissimo.orchestration.ir.steps import (
    ConfirmStep,
    DeriveStep,
    EnrichStep,
    MatchStep,
    RetrievePopulationStep,
)

from .models import EndpointPlan, StepRun, StepRunState, WorkflowRun


@dataclass(frozen=True)
class StepExecutionResult:
    """Physical execution results satisfying one semantic Step occurrence."""

    step_index: int
    executions: tuple[ExecutionResult, ...]


@dataclass(frozen=True)
class WorkflowExecutionResult:
    """Updated workflow lifecycle state and its transient physical results."""

    run: WorkflowRun
    steps: tuple[StepExecutionResult, ...]


class WorkflowExecutionAlignmentError(ValueError):
    """Raised before execution when a planned run and bindings do not align."""


class WorkflowExecutionError(RuntimeError):
    """Fail-fast execution error retaining updated state and partial results."""

    def __init__(
        self,
        message: str,
        *,
        workflow_run: WorkflowRun,
        completed_steps: tuple[StepExecutionResult, ...],
    ) -> None:
        super().__init__(message)
        self.workflow_run = workflow_run
        self.completed_steps = completed_steps


def execute_bound_call(
    call: BoundEndpointCall, executor: RegistryEndpointExecutor, *, evidence_budget=None,
) -> ExecutionResult:
    """Delegate one independently owned bound call to the physical executor."""

    plan = call.endpoint_plan
    if evidence_budget is not None:
        if evidence_budget["calls"] >= evidence_budget["limit"]:
            raise ExecutionPolicyLimitError(
                "evidence calls would exceed execution-policy limit "
                f"evidence_max_calls={evidence_budget['limit']}; narrow your search. "
                f"Policy source: {evidence_budget['source']}"
            )
        # Failed attempts consume the budget too; a bound ID-list batch is one.
        evidence_budget["calls"] += 1
    return executor.execute(
        broker=plan.broker,
        origin=plan.origin,
        endpoint=plan.endpoint,
        params=call.params,
    )


def _is_evidence_plan(step, plan: EndpointPlan) -> bool:
    """Shared accounting hook for Gets, confirmation and discovery follow-ups."""
    return (plan.native_filter_text is not None or isinstance(step, (ConfirmStep, EnrichStep)) or getattr(step, "op", None) == "prune" and bool(step.native_query)
            or isinstance(step, MatchStep) and bool(retrieval_sources(step))
            or plan.candidate_input_from_plan is not None)


def _native_receipt(step, call, result):
    """Keep the authored text beside the actual request and reject saturated results."""
    plan = call.endpoint_plan
    ceiling = ANTARES_SEARCH_RESULT_CEILING if plan.broker == "antares" else call.params["limit"]
    route = f"{plan.broker}/{plan.origin}/{plan.endpoint}"
    if not isinstance(result.payload, (list, tuple)):
        raise EndpointPaginationError(f"{route} native discovery did not return a row collection")
    if len(result.payload) >= ceiling:
        noun = "loci" if plan.broker == "antares" else "rows"
        raise ExecutionPolicyLimitError(f"{route} reached the native result ceiling of {ceiling} {noun}; narrow your search.")
    provenance = result.execution_provenance
    return replace(result, execution_provenance=replace(
        provenance, params={**dict(call.params), **dict(provenance.params),
                            "native_text": plan.native_filter_text or step.native_query_for(plan.broker, plan.origin).text},
    ))


def _execute_evidence_call(step, call, executor, *, budget=None, normalized_cache=None,
                           validate_semantic_model=True, allow_unknown=True):
    """One acquisition path for strict confirmation/Gets and automatic evidence."""
    automatic = call.endpoint_plan.required and (
        isinstance(step, EnrichStep) and step.evidence_for is not None or bool(call.endpoint_plan.discovery_evidence_from)
        or isinstance(step, MatchStep) and bool(retrieval_sources(step))
    )
    try:
        result = execute_bound_call(call, executor, **({"evidence_budget": budget} if budget is not None else {}))
        if (call.endpoint_plan.native_filter_text is not None
            or step.native_query is not None and step.native_query.form == "query"
            and not filters_retrieved_population(step) and not is_sql_search(step)):
            result = _native_receipt(step, call, result)
        if automatic:
            # Bound parameters are actual invocation evidence even when a fake or
            # client executor omits them. Native expanded parameters win.
            provenance = result.execution_provenance
            result = replace(result, execution_provenance=replace(
                provenance, params={**dict(call.params), **dict(provenance.params)},
            ))
            from alertissimo.orchestration.normalization.normalize import normalize_execution
            identity = result.internal_execution_id.value
            if normalized_cache is None or identity not in normalized_cache:
                portfolios = normalize_execution(result, validate_semantic_model=validate_semantic_model)
                if normalized_cache is not None:
                    normalized_cache[identity] = portfolios
        return (result,)
    except (EndpointPaginationError, ExecutionPolicyLimitError):
        raise  # Limits and unverified/truncated populations are always fatal.
    except Exception:
        if not automatic or not allow_unknown:
            raise
        return ()  # Missing required receipts identify failed candidates on replay.


def _plan_identity(plan: EndpointPlan) -> tuple[str, str, str]:
    return plan.broker, plan.origin, plan.endpoint


def _binding_plan_indexes(
    binding: StepBindingResult, endpoint_plan_count: int
) -> tuple[int, ...]:
    if binding.plan_indexes:
        indexes = binding.plan_indexes
    elif len(binding.bound_calls) == endpoint_plan_count:
        indexes = tuple(range(endpoint_plan_count))
    elif not binding.bound_calls and endpoint_plan_count == 0:
        indexes = ()
    else:
        raise WorkflowExecutionAlignmentError(
            f"step_index {binding.step_index} fan-out bindings require explicit "
            "plan_indexes"
        )
    if len(indexes) != len(binding.bound_calls):
        raise WorkflowExecutionAlignmentError(
            f"step_index {binding.step_index} plan index count does not match "
            "bound call count"
        )
    if any(index >= endpoint_plan_count for index in indexes):
        raise WorkflowExecutionAlignmentError(
            f"step_index {binding.step_index} binding references unavailable endpoint plan"
        )
    if set(indexes) != set(range(endpoint_plan_count)):
        raise WorkflowExecutionAlignmentError(
            f"step_index {binding.step_index} bindings do not cover every endpoint plan"
        )
    return indexes


def _validate_alignment(
    run: WorkflowRun, bindings: tuple[StepBindingResult, ...]
) -> None:
    if len(bindings) != len(run.steps):
        raise WorkflowExecutionAlignmentError(
            "binding count does not match WorkflowRun StepRun count "
            f"({len(bindings)} != {len(run.steps)})"
        )

    for position, (step_run, binding) in enumerate(zip(run.steps, bindings)):
        if step_run.state is not StepRunState.PLANNED:
            raise WorkflowExecutionAlignmentError(
                f"step_index {step_run.step_index} is {step_run.state.value}; "
                "execution requires planned state"
            )
        if binding.step_index != step_run.step_index:
            raise WorkflowExecutionAlignmentError(
                f"binding at position {position} has step_index {binding.step_index}; "
                f"expected {step_run.step_index}"
            )
        plan_indexes = _binding_plan_indexes(binding, len(step_run.endpoint_plans))
        for call_position, (plan_index, call) in enumerate(
            zip(plan_indexes, binding.bound_calls)
        ):
            owned_plan = step_run.endpoint_plans[plan_index]
            if call.endpoint_plan != owned_plan:
                raise WorkflowExecutionAlignmentError(
                    f"step_index {step_run.step_index} bound call {call_position} "
                    "does not match its owned EndpointPlan"
                )
            reference = owned_plan.execution_reuse_from
            if reference is None:
                continue
            if reference.step_index >= step_run.step_index:
                raise WorkflowExecutionAlignmentError(
                    "execution reuse must reference an earlier Step occurrence"
                )
            owner_step = run.steps[reference.step_index]
            if reference.plan_index >= len(owner_step.endpoint_plans):
                raise WorkflowExecutionAlignmentError(
                    "execution reuse references an unavailable endpoint plan"
                )
            owner_plan = owner_step.endpoint_plans[reference.plan_index]
            if _plan_identity(owner_plan) != _plan_identity(owned_plan):
                raise WorkflowExecutionAlignmentError(
                    "execution reuse requires identical physical endpoint identity"
                )
            if call.params:
                raise WorkflowExecutionAlignmentError(
                    "reused endpoint plan must not own independent invocation params"
                )


def _updated_run(run: WorkflowRun, step: StepRun) -> WorkflowRun:
    steps = list(run.steps)
    steps[step.step_index] = step
    return run.model_copy(update={"steps": tuple(steps)})


def _error_description(error: Exception) -> str:
    detail = str(error).strip()
    return f"{type(error).__name__}: {detail}" if detail else type(error).__name__


def _supplementary_warning(
    *, step_index: int, plan_index: int, plan: EndpointPlan, error: Exception
) -> str:
    return (
        f"supplementary endpoint plan failed (step_index {step_index}, "
        f"plan_index {plan_index}, {plan.broker}/{plan.origin}/{plan.endpoint}): "
        f"{_error_description(error)}"
    )


def execute_workflow_run(
    run: WorkflowRun,
    bindings: tuple[StepBindingResult, ...],
    executor: RegistryEndpointExecutor,
) -> WorkflowExecutionResult:
    """Execute independent calls once and reuse proven earlier executions.

    A failure of a required EndpointPlan remains fail-fast. A failure of a plan
    marked ``required=False`` is retained as a StepRun warning and execution
    continues. Successful results record the endpoint-plan indexes that produced
    them so later normalization never has to guess across a sparse plan/result set.

    Post-normalization semantic operations such as DeriveStep and MatchStep own no
    physical call. They remain planned here and are completed by the local semantic
    phase after normalized Portfolio data exists.
    """

    _validate_alignment(run, bindings)
    updated_run = run
    step_results: list[StepExecutionResult] = []
    execution_cache: dict[tuple[int, int], list[ExecutionResult]] = {}
    policy = getattr(executor, "policy", None) or load_execution_policy()
    evidence_budget = {"calls": 0, "limit": policy.evidence_max_calls, "source": policy.source_path}

    for step_run, binding in zip(run.steps, bindings):
        step = run.step_at(step_run.step_index)
        if isinstance(step, (DeriveStep, MatchStep)):
            step_results.append(
                StepExecutionResult(step_index=step_run.step_index, executions=())
            )
            continue

        executions: list[ExecutionResult] = []
        execution_plan_indexes: list[int] = []
        warnings: list[str] = []

        binding_plan_indexes = _binding_plan_indexes(
            binding, len(step_run.endpoint_plans)
        )
        for plan_index, call in zip(binding_plan_indexes, binding.bound_calls):
            plan = call.endpoint_plan
            try:
                reference = plan.execution_reuse_from
                if reference is None:
                    produced = _execute_evidence_call(
                        step, call, executor,
                        budget=evidence_budget if _is_evidence_plan(step, plan) else None,
                    )
                else:
                    cache_key = (reference.step_index, reference.plan_index)
                    try:
                        produced = tuple(execution_cache[cache_key])
                    except KeyError as error:
                        raise WorkflowExecutionAlignmentError(
                            "reused execution is not available from its declared owner "
                            f"{cache_key}"
                        ) from error
            except Exception as error:
                if not plan.required and not isinstance(error, EndpointPaginationError):
                    warnings.append(
                        _supplementary_warning(
                            step_index=step_run.step_index,
                            plan_index=plan_index,
                            plan=plan,
                            error=error,
                        )
                    )
                    continue

                partial_result = StepExecutionResult(
                    step_index=step_run.step_index, executions=tuple(executions)
                )
                step_results.append(partial_result)
                failed_step = step_run.model_copy(
                    update={
                        "state": StepRunState.FAILED,
                        "execution_ids": tuple(
                            item.internal_execution_id.value for item in executions
                        ),
                        "execution_plan_indexes": tuple(execution_plan_indexes),
                        "warnings": tuple(warnings),
                        "error": _error_description(error),
                    }
                )
                updated_run = _updated_run(updated_run, failed_step)
                raise WorkflowExecutionError(
                    f"step_index {step_run.step_index} execution failed: "
                    f"{_error_description(error)}",
                    workflow_run=updated_run,
                    completed_steps=tuple(step_results),
                ) from error

            if produced:
                warnings.extend(message for message in call.endpoint_spec.output_warnings if message not in warnings)
            executions.extend(produced)
            execution_plan_indexes.extend([plan_index] * len(produced))
            if reference is None:
                execution_cache.setdefault(
                    (step_run.step_index, plan_index), []
                ).extend(produced)

        step_results.append(
            StepExecutionResult(
                step_index=step_run.step_index, executions=tuple(executions)
            )
        )
        succeeded_step = step_run.model_copy(
            update={
                "state": StepRunState.SUCCEEDED,
                "time_reference": binding.reference_time,
                "execution_ids": tuple(
                    item.internal_execution_id.value for item in executions
                ),
                "execution_plan_indexes": tuple(execution_plan_indexes),
                "warnings": tuple(warnings),
                "error": None,
            }
        )
        updated_run = _updated_run(updated_run, succeeded_step)

    return WorkflowExecutionResult(run=updated_run, steps=tuple(step_results))


__all__ = [
    "StepExecutionResult",
    "WorkflowExecutionAlignmentError",
    "WorkflowExecutionError",
    "WorkflowExecutionResult",
    "execute_bound_call",
    "execute_workflow_run",
]
