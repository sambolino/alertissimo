"""Minimal runtime state for one invocation of an orchestration workflow."""

from __future__ import annotations

from enum import StrEnum
import math
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator, model_serializer

from alertissimo.orchestration.ir.models import CLAUSE_CONDITION_VERSION, WorkflowIR
from alertissimo.orchestration.ir.legacy import (
    ConfirmStep,
    FilterStep,
    GetStep,
    LookupStep,
    MatchStep,
    SearchStep,
    Step,
)
from alertissimo.orchestration.ir.predicates import Predicate


class RuntimeModel(BaseModel):
    """Common configuration for immutable runtime value objects."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class PredicateRealization(RuntimeModel):
    """How one endpoint will satisfy one semantic predicate.

    ``pushdown`` and ``residual`` remain semantic predicates. ``params`` contains
    only the physical request values proven equivalent to ``pushdown`` by the
    provider's predicate bindings. Residual evaluation happens after normalization.
    """

    pushdown: Predicate | None = None
    residual: Predicate | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_predicate_content(self) -> "PredicateRealization":
        if self.pushdown is None and self.residual is None:
            raise ValueError("predicate realization requires pushdown or residual content")
        if self.pushdown is None and self.params:
            raise ValueError("physical predicate params require semantic pushdown evidence")
        return self


class EndpointPlanRef(RuntimeModel):
    """Reference to one earlier physical endpoint plan in the same WorkflowRun."""

    step_index: int = Field(ge=0)
    plan_index: int = Field(ge=0)


class CandidateInputRef(RuntimeModel):
    """Reference to an earlier Step whose surviving objects supply target IDs.

    On an :class:`EndpointPlan` this is a physical binding dependency. On a local
    candidate-transforming :class:`StepRun` it identifies the earlier candidate
    population consumed by Filter/Match. External Match binds its summary positions
    rather than survey IDs to the counterpart cone. It says nothing about provider execution
    reuse or semantic evidence accumulation.
    """

    step_index: int = Field(ge=0)


class PlanCandidateInputRef(RuntimeModel):
    """Reference to an earlier physical plan in the same semantic Step.

    Composite physical realizations may first discover candidate identities and
    then use those normalized identities in a supplementary request. This
    relation remains runtime-only: it neither creates nor rewrites WorkflowIR
    Steps.
    """

    plan_index: int = Field(ge=0)


class MaterialInputRef(RuntimeModel):
    """Reference to an earlier Step semantic view that a later Step enriches.

    This is deliberately distinct from :class:`CandidateInputRef`: a provider Get
    may bind target IDs from an older Search/Match candidate owner while extending
    the immediately preceding accumulated semantic Portfolio snapshot.
    """

    step_index: int = Field(ge=0)


class TimeSelectionRealization(RuntimeModel):
    """Runtime evidence location; the relative intent remains in WorkflowIR."""

    mode: Literal["detection", "first", "last"]
    method: Literal["native", "material"]
    evidence_plan_index: int = Field(ge=0)
    payload: str = Field(min_length=1)
    complete: bool
    time_scale: Literal["utc", "tai"]
    payload_path: str = ""
    required_payload_paths: dict[int, str] = Field(default_factory=dict)
    response_identity: str | None = None
    target_parameter: str | None = None
    target_collection: Literal["csv"] | None = None
    detection_identity: Literal["measurement.identity.source_id"] | None = None
    reduction: Literal["min", "max"] | None = None


class LatestSelectionRealization(RuntimeModel):
    """Mapped coverage fields for required finite-population ranking evidence."""

    evidence_plan_index: int = Field(gt=0)
    discovery_identity: str
    evidence_identity: str
    recency_field: str
    history: TimeSelectionRealization | None = None
    discovery_partition: str | None = None
    evidence_partition: str | None = None


class EndpointPlan(RuntimeModel):
    """Physical identity selected for one semantic Step occurrence.

    ``required`` distinguishes physical calls that are necessary to satisfy the
    semantic Step from supplementary calls that improve completeness but may fail
    without failing the Step. The planner owns that distinction; the executor never
    infers optionality from endpoint names or provider behavior.

    ``parameter_sources`` carries compiled recipe IR paths or runtime roles to the
    binder. ``None`` preserves legacy endpoint-role assignment; an explicit mapping is authoritative
    even when empty. Request constants remain in ``request_params``. Neither form
    embeds an authored recipe or changes WorkflowIR. Tuple paths read the Step;
    the string ``target_id`` reads identities supplied by a candidate dependency.

    ``execution_reuse_from`` records that this semantic plan is satisfied by an
    earlier physical execution. ``candidate_input_from`` records a distinct case:
    this plan owns a new invocation whose runtime target values come from an
    earlier semantic candidate set. ``candidate_input_from_plan`` is the local
    composite equivalent: its values come from an earlier physical plan belonging
    to this same semantic Step. None of these relations changes or collapses
    WorkflowIR Steps.
    """

    broker: str
    origin: str
    endpoint: str
    semantic_type: str | None = None
    predicate_realization: PredicateRealization | None = None
    time_selection: TimeSelectionRealization | None = None
    latest_selection: LatestSelectionRealization | None = None
    # Clock of mapped recency; only comparison keys convert, never raw fields.
    recency_time_scale: Literal["utc", "tai"] = "utc"
    request_params: dict[str, Any] = Field(default_factory=dict)
    # None retains legacy endpoint-role binding. A recipe supplies an authoritative
    # map from physical parameters to IR paths, named operands, or a runtime role.
    parameter_sources: dict[
        str, tuple[str, ...] | dict[str, tuple[str, ...]] | Literal["target_id"]
    ] | None = None
    execution_reuse_from: EndpointPlanRef | None = None
    discovery_evidence_from: tuple[EndpointPlanRef, ...] = ()
    candidate_input_from: CandidateInputRef | None = None
    candidate_input_from_plan: PlanCandidateInputRef | None = None
    required: bool = True

    @model_serializer(mode="wrap")
    def omit_empty_discovery_evidence(self, handler):
        data = handler(self)
        if not self.discovery_evidence_from:
            data.pop("discovery_evidence_from", None)
        if self.recency_time_scale == "utc":
            data.pop("recency_time_scale", None)
        return data

    @model_validator(mode="after")
    def require_one_dependency_mode(self) -> "EndpointPlan":
        if self.discovery_evidence_from and self.execution_reuse_from is not None:
            raise ValueError("discovery evidence cannot combine with execution reuse")
        if len(set((ref.step_index, ref.plan_index) for ref in self.discovery_evidence_from)) != len(self.discovery_evidence_from):
            raise ValueError("discovery evidence references must be distinct")
        # Discovery evidence qualifies a candidate input; it is not a fourth
        # mutually exclusive physical dependency mode.
        dependencies = (
            self.execution_reuse_from,
            self.candidate_input_from,
            self.candidate_input_from_plan,
        )
        if sum(item is not None for item in dependencies) > 1:
            raise ValueError(
                "endpoint plan cannot combine execution reuse with candidate inputs"
            )
        return self


class StepRunState(StrEnum):
    """The deliberately small lifecycle vocabulary for a Step occurrence."""

    PENDING = "pending"
    PLANNED = "planned"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class LatestWalkCutoff(RuntimeModel):
    """Last examined candidate in (-UTC comparison MJD, survey, object ID) order.

    Delivered MJD fields retain their native scale; the cutoff is a comparison key.

    Examined means its identity was visited once and its discovery residual was
    assessed; if still eligible, its whole initial condition and every initial
    confirmation were assessed from required evidence, including permitted unknown
    outcomes. A proven discovery rejection also completes examination. Merely
    fetching a page, looking ahead or seeing a duplicate is not examination.
    """
    mjd: float
    origin: str = Field(min_length=1)
    object_id: str = Field(min_length=1)

    @field_validator("mjd", mode="before")
    @classmethod
    def finite_mjd(cls, value):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("walk cutoff requires finite MJD")
        return value


class LatestWalkReceipt(RuntimeModel):
    """Receipt for an ordered prefix or its complete fallback, never a new IR operation."""
    status: Literal["completed", "fell_back"]
    exhausted_plan_indexes: tuple[StrictInt, ...] = ()
    cutoff: LatestWalkCutoff | None = None
    discarded_execution_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def distinct_receipts(self):
        for values in (self.exhausted_plan_indexes, self.discarded_execution_ids):
            if len(set(values)) != len(values):
                raise ValueError("latest walk receipt indexes and IDs must be distinct")
        if any(not value for value in self.discarded_execution_ids):
            raise ValueError("latest walk discarded execution ID cannot be empty")
        if self.status == "completed" and self.discarded_execution_ids:
            raise ValueError("only a fallback may discard walk executions")
        return self


class StepRun(RuntimeModel):
    """Runtime state for one semantic Step occurrence.

    ``candidate_input_from`` is reserved for local candidate-transforming Steps such
    as Filter and Match. ``material_input_from`` is orthogonal: a targetless provider
    retrieval may preserve the same candidate population while extending an earlier
    semantic Portfolio snapshot.

    ``execution_plan_indexes`` aligns successful physical results in
    ``execution_ids`` with the endpoint-plan indexes that produced them. It is
    normally ``0..N-1``; sparse indexes occur when supplementary plans fail or
    candidate-dependent plans are vacuous while other plans still execute.

    ``vacuous_plan_indexes`` records candidate-dependent physical plans that were
    deliberately not invoked because their referenced runtime candidate partition
    was empty (after receipt-proven discovery decisions, when declared). This is
    distinct from endpoint failure or supplementary omission and lets normalization prove why a required physical plan legitimately has no
    execution result.
    """

    step_index: int = Field(ge=0)
    state: StepRunState = StepRunState.PENDING
    # Execution evidence for reproducible temporal checks during offline replay.
    time_reference: AwareDatetime | None = None
    endpoint_plans: tuple[EndpointPlan, ...] = ()
    candidate_input_from: CandidateInputRef | None = None
    material_input_from: MaterialInputRef | None = None
    execution_ids: tuple[str, ...] = ()
    execution_plan_indexes: tuple[int, ...] = ()
    vacuous_plan_indexes: tuple[int, ...] = ()
    warnings: tuple[str, ...] = ()
    error: str | None = None
    latest_walk: LatestWalkReceipt | None = None

    @model_serializer(mode="wrap")
    def omit_unset_latest_walk(self, handler):
        data = handler(self)
        if self.latest_walk is None:
            data.pop("latest_walk", None)
        return data

    @property
    def active_execution_plan_indexes(self):
        discarded = set(self.latest_walk.discarded_execution_ids) if self.latest_walk else set()
        indexes = self.execution_plan_indexes or tuple(range(len(self.execution_ids)))
        return tuple(index for index, eid in zip(indexes, self.execution_ids) if eid not in discarded)

    @model_validator(mode="after")
    def validate_execution_alignment_metadata(self) -> "StepRun":
        if self.latest_walk is not None:
            receipt = self.latest_walk
            if self.state != StepRunState.SUCCEEDED:
                raise ValueError("latest walk receipt requires succeeded execution")
            if any(index < 0 or index >= len(self.endpoint_plans) for index in receipt.exhausted_plan_indexes):
                raise ValueError("latest walk references an unknown exhausted plan index")
            if not set(receipt.discarded_execution_ids) <= set(self.execution_ids):
                raise ValueError("discarded executions must belong to the same step")
            walked = {index for index, plan in enumerate(self.endpoint_plans)
                      if plan.candidate_input_from is None and plan.candidate_input_from_plan is None
                      and plan.execution_reuse_from is None}
            if receipt.cutoff is None and not walked <= set(receipt.exhausted_plan_indexes):
                raise ValueError("null cutoff requires every walked plan to be exhausted")
            if receipt.status == "fell_back":
                active = set(self.active_execution_plan_indexes) | set(self.vacuous_plan_indexes)
                required = {index for index, plan in enumerate(self.endpoint_plans) if plan.required}
                if not required <= active or not walked <= set(receipt.exhausted_plan_indexes):
                    raise ValueError("fell_back requires completed fallback results")
        if self.execution_plan_indexes:
            if len(self.execution_plan_indexes) != len(self.execution_ids):
                raise ValueError(
                    "execution_plan_indexes must align one-to-one with execution_ids"
                )
            if tuple(sorted(self.execution_plan_indexes)) != self.execution_plan_indexes:
                raise ValueError("execution_plan_indexes must be in endpoint-plan order")
            if any(
                index < 0 or index >= len(self.endpoint_plans)
                for index in self.execution_plan_indexes
            ):
                raise ValueError("execution_plan_indexes reference unknown endpoint plans")

        if self.vacuous_plan_indexes:
            if len(set(self.vacuous_plan_indexes)) != len(self.vacuous_plan_indexes):
                raise ValueError("vacuous_plan_indexes must not contain duplicates")
            if tuple(sorted(self.vacuous_plan_indexes)) != self.vacuous_plan_indexes:
                raise ValueError("vacuous_plan_indexes must be in endpoint-plan order")
            if any(
                index < 0 or index >= len(self.endpoint_plans)
                for index in self.vacuous_plan_indexes
            ):
                raise ValueError("vacuous_plan_indexes reference unknown endpoint plans")
            if set(self.active_execution_plan_indexes) & set(self.vacuous_plan_indexes):
                raise ValueError(
                    "endpoint plan cannot be both executed and vacuous"
                )
            if any(
                self.endpoint_plans[index].candidate_input_from is None
                and self.endpoint_plans[index].candidate_input_from_plan is None
                for index in self.vacuous_plan_indexes
            ):
                raise ValueError(
                    "vacuous_plan_indexes may reference only candidate-dependent endpoint plans"
                )

        return self


class WorkflowRun(RuntimeModel):
    """Runtime state for one invocation of a declarative WorkflowIR."""

    workflow: WorkflowIR
    steps: tuple[StepRun, ...]
    # Planner output only: recomputed on planning, never stored in workflow/run
    # serialization or mixed into scientific/acquisition StepRun warnings.
    expected_calls: dict[str, dict[str, Any]] = Field(default_factory=dict, exclude=True)
    plan_warnings: tuple[str, ...] = Field(default=(), exclude=True)

    def __eq__(self, other):
        if not isinstance(other, WorkflowRun):
            return NotImplemented
        # Transient estimates are not execution state. Saved/reloaded runs retain
        # their existing scientific/lifecycle equality without persisting costs.
        return self.workflow == other.workflow and self.steps == other.steps

    @model_validator(mode="after")
    def validate_step_alignment(self) -> "WorkflowRun":
        # Full workflow validation belongs here: compiler material proofs may
        # inspect a temporary IR prefix before its initial Filter is emitted.
        for owner, step in enumerate(self.workflow.steps):
            if not isinstance(step, (SearchStep, LookupStep)) or step.selection is None:
                continue
            boundary = step.selection.after_step
            if boundary is None:
                continue
            if not owner < boundary < len(self.workflow.steps):
                raise ValueError("latest after_step must reference a later existing initial Filter")
            selected_at = self.workflow.steps[boundary]
            if self.workflow.dsl_version >= CLAUSE_CONDITION_VERSION:
                if not isinstance(selected_at, (FilterStep, ConfirmStep)):
                    raise ValueError("latest after_step must reference a selection stage")
                if any(isinstance(item, (SearchStep, LookupStep))
                       or isinstance(item, (GetStep, ConfirmStep)) and item.target is not None
                       for item in self.workflow.steps[owner + 1:boundary + 1]):
                    raise ValueError("latest after_step must stay within its candidate population")
                continue
            if isinstance(selected_at, ConfirmStep):
                initial_filter_seen = confirmation_seen = False
                for item in self.workflow.steps[owner + 1:boundary + 1]:
                    if isinstance(item, GetStep) and item.target is None:
                        continue
                    if isinstance(item, FilterStep) and item.predicate is not None and not initial_filter_seen and not confirmation_seen:
                        initial_filter_seen = True
                        continue
                    if isinstance(item, ConfirmStep) and item.target is None:
                        confirmation_seen = True
                        continue
                    raise ValueError("latest after_step Confirm may cross only initial evidence and confirmation")
                continue
            if not isinstance(selected_at, FilterStep) or selected_at.predicate is None:
                raise ValueError("latest after_step must reference an initial Filter with a predicate")
            if any(not isinstance(item, GetStep) or item.target is not None
                   for item in self.workflow.steps[owner + 1:boundary]):
                raise ValueError("latest after_step may cross only targetless evidence Gets")
        expected = list(range(len(self.workflow.steps)))
        actual = [step.step_index for step in self.steps]
        if actual != expected:
            raise ValueError(
                "StepRun indices must cover WorkflowIR steps exactly in order "
                f"(expected {expected}, got {actual})"
            )
        for step_run in self.steps:
            step = self.workflow.steps[step_run.step_index]
            if isinstance(step, MatchStep) and step.sources and step_run.endpoint_plans and self.workflow.dsl_version < 12:
                raise ValueError("external counterpart acquisition requires version 12; recompile from its DSL text")
            if isinstance(step, MatchStep) and step.sources and step_run.endpoint_plans:
                from alertissimo.orchestration.matching.match import _position_match_contract
                _position_match_contract(step)
                if step_run.candidate_input_from is None or step_run.material_input_from is not None:
                    raise ValueError("external Match requires one candidate/material input on its StepRun")
                for plan in step_run.endpoint_plans:
                    source = step.sources[0]
                    if (plan.broker, plan.origin) != (source.broker, source.origin):
                        raise ValueError("counterpart endpoint plans must belong to the declared source pair")
                    if plan.execution_reuse_from is not None or plan.discovery_evidence_from:
                        raise ValueError("external Match cones cannot reuse discovery or ID-targeted executions")
                    if plan.candidate_input_from_plan is None and plan.candidate_input_from != step_run.candidate_input_from:
                        raise ValueError("counterpart cone must consume the Match candidate input")
            candidate_reference = step_run.candidate_input_from
            if candidate_reference is not None:
                if candidate_reference.step_index >= step_run.step_index:
                    raise ValueError(
                        "candidate input must reference an earlier Step occurrence "
                        f"(step_index {step_run.step_index}, reference step_index "
                        f"{candidate_reference.step_index})"
                    )
                if candidate_reference.step_index >= len(self.steps):
                    raise ValueError("candidate input references unknown Step occurrence")

            material_reference = step_run.material_input_from
            if material_reference is not None:
                if material_reference.step_index >= step_run.step_index:
                    raise ValueError(
                        "material input must reference an earlier Step occurrence "
                        f"(step_index {step_run.step_index}, reference step_index "
                        f"{material_reference.step_index})"
                    )
                if material_reference.step_index >= len(self.steps):
                    raise ValueError("material input references unknown Step occurrence")

            for plan_index, plan in enumerate(step_run.endpoint_plans):
                for evidence in plan.discovery_evidence_from:
                    if evidence.step_index >= step_run.step_index:
                        raise ValueError("discovery evidence must reference an earlier Step")
                    owner = self.steps[evidence.step_index]
                    if not isinstance(self.workflow.steps[evidence.step_index], SearchStep):
                        raise ValueError("discovery evidence must reference a discovery Search")
                    if evidence.plan_index >= len(owner.endpoint_plans):
                        raise ValueError("discovery evidence references unknown endpoint plan")
                    root = owner.endpoint_plans[evidence.plan_index]
                    if (root.candidate_input_from is not None or root.candidate_input_from_plan is not None
                        or root.execution_reuse_from is not None or not root.required):
                        raise ValueError("discovery evidence must reference a root discovery plan")
                    if root.origin != plan.origin or root.broker != plan.broker:
                        raise ValueError("discovery evidence must belong to the same survey and broker")
                reference = plan.execution_reuse_from
                if reference is not None:
                    if reference.step_index >= step_run.step_index:
                        raise ValueError(
                            "execution reuse must reference an earlier Step occurrence "
                            f"(step_index {step_run.step_index}, plan_index {plan_index}, "
                            f"reference step_index {reference.step_index})"
                        )
                    if reference.step_index >= len(self.steps):
                        raise ValueError("execution reuse references unknown Step occurrence")
                    owner = self.steps[reference.step_index]
                    if reference.plan_index >= len(owner.endpoint_plans):
                        raise ValueError(
                            "execution reuse references unknown endpoint plan "
                            f"({reference.step_index}, {reference.plan_index})"
                        )

                candidate_reference = plan.candidate_input_from
                if candidate_reference is not None:
                    if candidate_reference.step_index >= step_run.step_index:
                        raise ValueError(
                            "candidate input must reference an earlier Step occurrence "
                            f"(step_index {step_run.step_index}, plan_index {plan_index}, "
                            f"reference step_index {candidate_reference.step_index})"
                        )
                    if candidate_reference.step_index >= len(self.steps):
                        raise ValueError("candidate input references unknown Step occurrence")

                plan_reference = plan.candidate_input_from_plan
                if plan_reference is not None and plan_reference.plan_index >= plan_index:
                    raise ValueError(
                        "same-step candidate input must reference an earlier endpoint "
                        f"plan (step_index {step_run.step_index}, plan_index {plan_index}, "
                        f"reference plan_index {plan_reference.plan_index})"
                    )
        return self

    @classmethod
    def from_workflow(cls, workflow: WorkflowIR) -> "WorkflowRun":
        return cls(
            workflow=workflow,
            steps=tuple(
                StepRun(step_index=index) for index in range(len(workflow.steps))
            ),
        )

    def step_at(self, index: int) -> Step:
        return self.workflow.steps[index]

    def step_run_at(self, index: int) -> StepRun:
        return self.steps[index]


__all__ = [
    "CandidateInputRef",
    "EndpointPlan",
    "EndpointPlanRef",
    "MaterialInputRef",
    "PlanCandidateInputRef",
    "PredicateRealization",
    "StepRun",
    "StepRunState",
    "WorkflowRun",
]
