#!/usr/bin/env python3
"""Live incremental DSL Filter -> survivor-bound Get acceptance.

The first public-facade call discovers a bounded Lasair/ZTF candidate set and
materializes Fink evidence. The second call appends only::

    filter any lightcurve@ztf:fink.points.quality.real_bogus >= <threshold>
    fetch lightcurve via lasair

The acceptance proves that prior provider calls are replayed from the first result,
while new Lasair calls are bound only to Filter survivors, with registry batching. Live data
may make the survivor set empty or unchanged; those cases are INCONCLUSIVE rather
than architecture failures.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from typing import Any, Mapping

from dotenv import load_dotenv

import alertissimo.api as api
from alertissimo.data_layer.execution import EndpointRegistry, RegistryEndpointExecutor
from alertissimo.dsl import SurfaceFragment
from alertissimo.orchestration.normalization import summary_object_identity
from alertissimo.orchestration.pipeline import StagedWorkflowResult
from alertissimo.orchestration.runtime import PlanCandidateInputRef


DEFAULT_RA = 124.87996115142856
DEFAULT_DEC = -6.0205001
DEFAULT_RADIUS_ARCSEC = 300.0
DEFAULT_THRESHOLD = 0.8


@dataclass(frozen=True)
class RecordedCall:
    broker: str
    origin: str
    endpoint: str
    params: dict[str, Any]


class RecordingEndpointExecutor:
    """Record calls reaching the real executor at the bound-call boundary."""

    def __init__(self, delegate: RegistryEndpointExecutor) -> None:
        self.delegate = delegate
        self.calls: list[RecordedCall] = []

    def execute(
        self,
        broker: str,
        origin: str,
        endpoint: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ):
        self.calls.append(
            RecordedCall(
                broker=broker,
                origin=origin,
                endpoint=endpoint,
                params=dict(params or {}),
            )
        )
        return self.delegate.execute(
            broker=broker,
            origin=origin,
            endpoint=endpoint,
            params=params,
            headers=headers,
        )


def _object_ids(step_output) -> tuple[str, ...]:
    found: list[str] = []
    for portfolio in step_output.portfolios:
        identity = summary_object_identity(portfolio)
        if identity is None:
            raise RuntimeError("Portfolio has no unambiguous summary object identity")
        origin, object_id = identity
        if origin != "ztf":
            raise RuntimeError(f"unexpected candidate origin: {origin!r}")
        if object_id not in found:
            found.append(object_id)
    return tuple(found)


def _bound_object_ids(params: Mapping[str, Any]) -> tuple[str, ...]:
    value = params.get("objectIds")
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(item for item in value.split(",") if item)
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return (str(value),)


def _assert_first_pass_calls(first, recorded_calls: tuple[RecordedCall, ...]) -> None:
    """Account for the composite discovery and any physical binding batches."""

    search_plans = first.run.steps[0].endpoint_plans
    if [(plan.broker, plan.origin, plan.endpoint) for plan in search_plans] != [
        ("lasair", "ztf", "cone"), ("lasair", "ztf", "query"),
    ]:
        raise RuntimeError("first pass expected Lasair/ZTF cone and compact query plans")
    if [plan.required for plan in search_plans] != [True, False]:
        raise RuntimeError("first-pass cone must be required and compact query supplementary")
    if search_plans[1].candidate_input_from_plan != PlanCandidateInputRef(plan_index=0):
        raise RuntimeError("first-pass compact query must consume the cone candidates")
    expected = tuple(
        RecordedCall(
            call.endpoint_plan.broker, call.endpoint_plan.origin,
            call.endpoint_plan.endpoint, dict(call.params),
        )
        for binding in first.staged.bindings
        for call in binding.bound_calls
    )
    if recorded_calls != expected:
        raise RuntimeError("first-pass executor calls differ from staged physical bindings")


def _assert_survivor_calls(calls: tuple[RecordedCall, ...], survivor_ids: tuple[str, ...]) -> None:
    """Require only survivor-bound Lasair history calls, allowing registry batches."""

    if not calls:
        raise RuntimeError("non-empty Filter survivors produced no continuation call")
    bound_ids: list[str] = []
    for call in calls:
        if (call.broker, call.origin, call.endpoint) != ("lasair", "ztf", "lightcurves"):
            raise RuntimeError(f"unexpected new continuation call: {call!r}")
        ids = _bound_object_ids(call.params)
        if not ids:
            raise RuntimeError("continuation made an empty target call")
        bound_ids.extend(ids)
    if len(bound_ids) != len(set(bound_ids)) or set(bound_ids) != set(survivor_ids):
        raise RuntimeError(
            "continued Lasair binding differs from Filter survivors: "
            f"bound={bound_ids!r}, survivors={list(survivor_ids)!r}"
        )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ra", type=float, default=DEFAULT_RA)
    parser.add_argument("--dec", type=float, default=DEFAULT_DEC)
    parser.add_argument("--radius-arcsec", type=float, default=DEFAULT_RADIUS_ARCSEC)
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    load_dotenv(override=False)

    first_source = f"""objects from ztf via lasair
inside ({args.ra}, {args.dec}, {args.radius_arcsec}arcsec)
fetch lightcurve via fink
"""
    continuation_source = f"""filter any lightcurve@ztf:fink.points.quality.real_bogus >= {args.threshold}
fetch lightcurve via lasair
"""

    print("=== FIRST PASS ===")
    print(first_source.rstrip())
    print()

    registry = EndpointRegistry()
    executor = RecordingEndpointExecutor(
        RegistryEndpointExecutor(registry=registry)
    )
    first_validation = api.validate_dsl(first_source)
    if not first_validation.is_valid or not first_validation.is_runnable:
        raise RuntimeError(f"first-pass validation failed: {first_validation!r}")
    if executor.calls:
        raise RuntimeError("first-pass validation contacted a provider")

    first = api.execute_dsl(
        first_source,
        name="live incremental continuation: first pass",
        registry=registry,
        executor=executor,
    )
    first_calls = tuple(executor.calls)

    if api._active_workflow is not first.staged:
        raise RuntimeError("first pass did not retain its generic staged workflow")
    if not isinstance(api._active_workflow, StagedWorkflowResult):
        raise RuntimeError("active state is not a StagedWorkflowResult")
    if hasattr(api._active_workflow, "source") or hasattr(api._active_workflow, "surface"):
        raise RuntimeError("active middle-layer state leaked DSL artifacts")

    if [step.op for step in first.workflow.steps] != [
        "population",
        "get_lightcurve",
    ]:
        raise RuntimeError(
            f"unexpected first-pass workflow: {[step.op for step in first.workflow.steps]!r}"
        )
    _assert_first_pass_calls(first, first_calls)

    print("=== CONTINUATION ===")
    print(continuation_source.rstrip())
    print()

    validation = api.validate_dsl(continuation_source)
    if not validation.is_valid or not validation.is_runnable:
        raise RuntimeError(
            "continuation validation failed: "
            f"parse={validation.parse_error!r} "
            f"semantic={validation.semantic!r} "
            f"lowering={validation.lowering_error!r}"
        )
    if tuple(executor.calls) != first_calls:
        raise RuntimeError("continuation validation contacted a provider")
    if not isinstance(validation.surface, SurfaceFragment):
        raise RuntimeError("continuation was not parsed by the DSL fragment grammar")
    if validation.compilation is None or tuple(
        validation.compilation.workflow.steps[: len(first.workflow.steps)]
    ) != tuple(first.workflow.steps):
        raise RuntimeError("fragment compilation changed the prior WorkflowIR prefix")

    second = api.execute_dsl(
        continuation_source,
        name="live incremental continuation: cumulative result",
        registry=registry,
        executor=executor,
    )
    new_calls = tuple(executor.calls[len(first_calls) :])

    if second.source != continuation_source:
        raise RuntimeError("DSL response source is not the submitted fragment")
    if api._active_workflow is not second.staged:
        raise RuntimeError("continuation did not replace the active staged workflow")

    expected_ops = [
        "population",
        "get_lightcurve",
        "prune",
        "get_lightcurve",
    ]
    if [step.op for step in second.workflow.steps] != expected_ops:
        raise RuntimeError(
            f"unexpected cumulative workflow: {[step.op for step in second.workflow.steps]!r}"
        )
    if second.run.steps[2].execution_ids:
        raise RuntimeError("local FilterStep fabricated a physical execution")

    first_execution_ids = {
        execution.internal_execution_id.value
        for step in first.staged.execution.steps
        for execution in step.executions
    }
    replayed_execution_ids = {
        execution.internal_execution_id.value
        for step in second.staged.execution.steps[: len(first.staged.execution.steps)]
        for execution in step.executions
    }
    if replayed_execution_ids != first_execution_ids:
        raise RuntimeError("continuation did not preserve prior physical execution IDs")

    before_ids = _object_ids(first.result.steps[-1])
    survivor_ids = _object_ids(second.result.steps[2])
    downstream_ids = _object_ids(second.result.steps[3])

    print("=== INCREMENTAL PHYSICAL CALLS ===")
    print("Workflow state:   retained by execute_dsl")
    print(f"First-pass calls: {len(first_calls)}")
    for call in first_calls:
        print(f"  {call.broker}/{call.origin}/{call.endpoint} params={call.params}")
    print(f"New calls:        {len(new_calls)}")
    for call in new_calls:
        print(f"  {call.broker}/{call.origin}/{call.endpoint} params={call.params}")
    print()

    print("=== CANDIDATE FLOW ===")
    print(f"Fink materialized candidates: {len(before_ids)} {list(before_ids)}")
    print(f"Filter survivors:             {len(survivor_ids)} {list(survivor_ids)}")
    print(f"Lasair normalized objects:    {len(downstream_ids)} {list(downstream_ids)}")
    print()

    if not set(survivor_ids).issubset(before_ids):
        raise RuntimeError("Filter introduced identities absent from its input")

    if not survivor_ids:
        if new_calls:
            raise RuntimeError("empty Filter result still invoked the live executor")
        if second.run.steps[3].execution_ids:
            raise RuntimeError("empty downstream candidate set fabricated an execution")
        print("OK: empty Filter result made the continued Get vacuous")
        print("INCONCLUSIVE: live filter selected zero objects")
        return 3

    _assert_survivor_calls(new_calls, survivor_ids)
    if set(downstream_ids) != set(survivor_ids):
        raise RuntimeError(
            "continued Lasair normalization differs from Filter survivors: "
            f"normalized={list(downstream_ids)!r}, survivors={list(survivor_ids)!r}"
        )

    print("OK: prior provider executions were replayed without live re-execution")
    print("OK: continued Lasair target binding equals the Filter survivor set")
    print("OK: downstream normalization preserves survivor identities")

    if set(survivor_ids) == set(before_ids):
        print("INCONCLUSIVE: live filter kept every candidate; narrowing was not exercised")
        return 3

    print(f"OK: Filter narrowed candidates from {len(before_ids)} to {len(survivor_ids)}")
    print()
    print("LIVE DSL CONTINUATION ACCEPTANCE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
