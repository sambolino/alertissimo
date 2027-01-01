"""Canonical workflow intent and its versioned load boundary."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import model_validator

from .operations import IRModel, NonEmptyStr
from .predicates import Predicate, and_predicates
from .steps import ClassifyStep, DeriveStep, RetrieveLightcurveStep, EnrichStep, MatchStep, PruneStep, RecencyPlacement, RecencyStep, RetrievePopulationStep, StepUnion


CONTEST_QUANTIFIER_VERSION = 31
CONTEST_EVERY_VERSION = 32
SUMMARY_RETRIEVAL_VERSION = 37
WITH_AND_COUNT_VERSION = 38
FIXED_BAND_VALIDATION_VERSION = 40
DELIVERY_LANGUAGE_VERSION = 41
UNIT_LITERAL_VERSION = 43
VALUE_QUANTIFICATION_VERSION = 44
CLAUSE_CONDITION_VERSION = 45
IR_OPERATIONS_VERSION = 46
FETCH_DERIVE_VERSION = 47
CURRENT_DSL_VERSION = 50
LIGHTCURVE_DERIVATION_METHOD = "photometry_v1"
LIGHTCURVE_DERIVATION_ARRAYS = frozenset({"points", "forced_photometry_points", "magnitude_rate_points", "color_points"})


class _VersionedWorkflow(IRModel):
    """Keep programmatic defaults distinct from the version of stored intent."""

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        schema = handler(source)
        # Deserialization must bypass the construction default, including when
        # a workflow is nested inside another model or a TypeAdapter.
        # Model validators can wrap the model schema. Set the flag on the model,
        # while returning the complete schema so those validators still run.
        model_schema = schema
        while model_schema["type"] in {"function-before", "function-after", "function-wrap"}:
            model_schema = model_schema["schema"]
        if model_schema["type"] != "model":
            raise TypeError("WorkflowIR core schema must contain a model")
        model_schema["custom_init"] = False
        return schema


class WorkflowIR(_VersionedWorkflow):
    """An ordered collection of steps, with no execution state.
    """

    steps: list[StepUnion]
    name: NonEmptyStr | None = None
    description: NonEmptyStr | None = None
    dsl_version: Literal[CURRENT_DSL_VERSION] = CURRENT_DSL_VERSION

    @model_validator(mode="before")
    @classmethod
    def migrate_stored_intent(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        version = value.get("dsl_version", 1)
        if type(version) is not int or version < 1:
            raise ValueError("dsl_version must be a positive integer")
        if version > CURRENT_DSL_VERSION:
            raise ValueError(f"DSL version {version} is newer than supported version {CURRENT_DSL_VERSION}")
        if version == CURRENT_DSL_VERSION:
            return value
        if version >= FETCH_DERIVE_VERSION:
            return {**value, "dsl_version": CURRENT_DSL_VERSION}
        from .migration import migrate_workflow, refuse_old_derivations

        refuse_old_derivations(value)
        if version == IR_OPERATIONS_VERSION:
            return {**value, "dsl_version": CURRENT_DSL_VERSION}

        return migrate_workflow(value)

    def __init__(self, **data: Any) -> None:
        data.setdefault("dsl_version", CURRENT_DSL_VERSION)
        super().__init__(**data)

    def continuation_refusal(self) -> str | None:
        if any(
            binding.element is not None and binding.element_domain is None
            for step in self.steps if isinstance(step, MatchStep) and step.binds_measurement_extremum
            for binding in step.bindings
        ):
            return (
                "this workflow's first or last measurement binding has changed meaning; "
                "recompile from its DSL text"
            )
        return None

    @model_validator(mode="after")
    def evidence_contract(self) -> WorkflowIR:
        population = None
        for index, step in enumerate(self.steps):
            if isinstance(step, RetrievePopulationStep):
                population = index
            if not isinstance(step, EnrichStep) or step.evidence_for is None:
                continue
            target = step.evidence_for
            if not 0 <= target < len(self.steps):
                raise ValueError("evidence_for must reference a condition in the same workflow")
            owner = self.steps[target]
            if target < index:
                if (target != population or not isinstance(owner, RetrievePopulationStep)
                    or owner.condition is None or step.target is not None or any(
                        not isinstance(item, EnrichStep) or item.evidence_for != target or item.condition is not None
                        for item in self.steps[target + 1:index]
                    )):
                    raise ValueError("population evidence must immediately follow its conditioned population")
                continue
            derivation_input = isinstance(owner, (ClassifyStep, DeriveStep)) and isinstance(step, RetrieveLightcurveStep)
            if not derivation_input and (not isinstance(owner, (PruneStep, EnrichStep)) or owner.condition is None):
                raise ValueError("evidence_for must reference a prune, a conditioned enrichment, or a derivation")
            if population is None or step.target is not None or any(
                not isinstance(item, EnrichStep) or item.condition is not None
                for item in self.steps[index:target]
            ):
                raise ValueError("evidence_for must serve the next condition of its population")
        return self


    @model_validator(mode="after")
    def bind_occurrence_context(self) -> WorkflowIR:
        counterparts = self.counterpart_populations()
        origins = ()
        active_sources = ()
        named = {}
        steps = list(self.steps)
        for index, original in enumerate(self.steps):
            if isinstance(original, RetrievePopulationStep):
                if index not in counterparts:
                    active_sources = tuple(original.sources)
                    origins = tuple(dict.fromkeys(source.origin for source in active_sources if source.origin))
                step = original.model_copy()
                entry = self.recency_for(index) if index not in counterparts else None
                step._recency = (RecencyPlacement(entry[1].count, entry[0] - 1 if entry[0] > index + 1 else None)
                                 if entry is not None else None)
            elif isinstance(original, MatchStep):
                step = original.model_copy()
                step._candidate_origins = origins
                probe = (next(iter(self.match_probe_indices(index)), None) if step.pairwise
                         else next((owner for owner, match in counterparts.items() if match == index), None))
                step._counterpart = steps[probe] if probe is not None else None
                if step.pairwise:
                    owners = self.match_population_indices(index)
                    step._candidate_origins = tuple(dict.fromkeys(
                        source.origin for owner in owners for source in steps[owner].sources if source.origin
                    ))
            else:
                step = original
                if isinstance(step, PruneStep) and any(query.source not in active_sources for query in step.native_queries):
                    raise ValueError("a native prune must query a source of the active population")
            if isinstance(step, (RetrievePopulationStep, MatchStep)):
                named[step.name or f"set_{index}"] = step
            steps[index] = step
        self.steps = steps
        return self

    def population_evidence_end(self, population: int) -> int:
        """Index at which a population's full condition can be evaluated."""
        end = population
        for index in range(population + 1, len(self.steps)):
            step = self.steps[index]
            if not isinstance(step, EnrichStep) or step.evidence_for != population:
                break
            end = index
        return end

    def local_retrieval_condition(self, index: int) -> Predicate | None:
        step = self.steps[index]
        if isinstance(step, RetrievePopulationStep) and self.population_evidence_end(index) > index:
            return None
        if (isinstance(step, EnrichStep) and step.evidence_for is not None
            and step.evidence_for < index and self.population_evidence_end(step.evidence_for) == index):
            return and_predicates((self.steps[step.evidence_for].condition, step.condition))
        return step.condition

    def recency_for(self, population: int) -> tuple[int, RecencyStep] | None:
        """Locate the recency occurrence belonging to a discovery population."""
        companions = self.counterpart_populations()
        for index in range(population + 1, len(self.steps)):
            step = self.steps[index]
            if (isinstance(step, RetrievePopulationStep) and index not in companions
                    or isinstance(step, MatchStep) and step.pairwise):
                return None
            if isinstance(step, RecencyStep):
                return index, step
        return None

    def match_population_indices(self, index: int) -> tuple[int, int]:
        step = self.steps[index]
        named = {item.name: owner for owner, item in enumerate(self.steps[:index])
                 if isinstance(item, RetrievePopulationStep) and item.name}
        try:
            left, right = (named[binding.set] for binding in step.bindings)
        except (KeyError, ValueError) as error:
            raise ValueError("match requires two previously declared populations") from error
        if left == right:
            raise ValueError("named match requires two distinct populations")
        return left, right

    def population_block_end(self, owner: int, limit: int) -> int:
        return next((index - 1 for index in range(owner + 1, limit)
                     if isinstance(self.steps[index], (RetrievePopulationStep, MatchStep))), limit - 1)

    def match_input_indices(self, index: int) -> tuple[int, int]:
        return tuple(self.population_block_end(owner, index) for owner in self.match_population_indices(index))

    def match_probe_indices(self, index: int) -> tuple[int, ...]:
        return tuple(owner for owner in self.match_population_indices(index)
                     if self.steps[owner].target is None and self.steps[owner].where is None
                     and self.population_block_end(owner, index) == owner)

    def counterpart_populations(self) -> dict[int, int]:
        named = {}
        counterparts = {}
        for index, step in enumerate(self.steps):
            if isinstance(step, MatchStep) and step.pairwise:
                for owner in self.match_probe_indices(index):
                    counterparts[owner] = index
            elif isinstance(step, MatchStep) and step.bindings[0].set != step.bindings[1].set:
                owner = named.get(step.bindings[1].set)
                if owner is not None and owner == index - 1:
                    candidate = self.steps[owner]
                    if candidate.target is None and candidate.where is None:
                        counterparts[owner] = index
            if isinstance(step, RetrievePopulationStep) and step.name:
                named[step.name] = index
        return counterparts


# P10a exposed the version-specific name while the v45 writer was still active.
WorkflowIRV46 = WorkflowIR
