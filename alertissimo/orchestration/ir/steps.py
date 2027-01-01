"""Schedulable steps for IR v46.

Retrieval steps bring objects or products into the program. A monitor repeats
population retrieval and the subsequent steps.

Transformation steps narrow, combine, derive or analyse material already in the
program. Confirmation asks its voices about the material and narrows the set.

Action steps act outside the program.
"""

from __future__ import annotations

from datetime import timedelta
import re
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import Field, PrivateAttr, StrictInt, field_validator, model_serializer, model_validator

from .operations import (
    Binding, Cone, Position, IRModel, NonEmptyStr, PositiveFloat, Source, Subject, TargetSelector,
    _require_non_negative_delta, validate_required_components,
)
from .predicates import (
    NativeQuery, Predicate, QuantifierPredicate, SemanticReference, SpatialRelation, TemporalRelation,
    and_predicates, conjuncts, predicate_children, relation_subjects, temporal_relation, validate_collection_predicate,
)


class Step(IRModel):
    @property
    def native_queries(self) -> tuple[NativeQuery, ...]:
        return tuple(node for node in conjuncts(getattr(self, "where", None)) if isinstance(node, NativeQuery))

    @property
    def native_query(self) -> NativeQuery | None:
        return next(iter(self.native_queries), None)

    def native_query_for(self, broker: str, origin: str) -> NativeQuery | None:
        return next((query for query in self.native_queries
                     if query.source.broker in (None, broker) and query.source.origin in (None, origin)), None)

    @property
    def condition(self) -> Predicate | None:
        """The ontology condition after extracting standalone routing relations."""
        return and_predicates(tuple(
            node for node in conjuncts(getattr(self, "where", None))
            if not isinstance(node, (NativeQuery, SpatialRelation)) and temporal_relation(node) is None
        ))

    @model_validator(mode="after")
    def validate_where(self):
        where = getattr(self, "where", None)
        if where is None:
            return self

        sources = getattr(self, "sources", getattr(self, "voices", ()))
        bindings = {binding.alias or binding.set: binding for binding in getattr(self, "bindings", ())}
        if getattr(self, "pairwise", False):
            for binding in self.bindings:
                bindings.setdefault(binding.set, Subject(set=binding.set, grain="event" if binding.grain == "event" else "object"))

        def validate_subject(subject: Subject, quantified: tuple[Subject, ...]):
            binding = bindings.get(subject.set)
            if bindings and binding is None:
                raise ValueError("every match subject must name a binding")
            if binding is not None and binding.grain != subject.grain:
                raise ValueError("match subject and binding must have the same grain")
            if (subject.grain == "measurement" and subject.element is None and subject not in quantified
                and not (binding is not None and (binding.element is not None or binding.quantifier is not None))):
                raise ValueError("a measurement subject without an element requires a quantifier")

        def visit(node, quantified=()):
            if isinstance(node, NativeQuery):
                if node.source not in sources and not isinstance(self, PruneStep):
                    raise ValueError("NativeQuery.source must be among the step's sources or voices")
                if node.source.broker is None and len({source.broker for source in sources}) > 1:
                    raise ValueError("NativeQuery requires an explicit broker when several are available")
            if isinstance(node, QuantifierPredicate) and node.subject is not None:
                quantified = (*quantified, node.subject)
                validate_subject(node.subject, quantified)
            for subject in relation_subjects(node):
                validate_subject(subject, quantified)
            for child in predicate_children(node):
                visit(child, quantified)

        visit(where)
        validate_collection_predicate(where, origins=tuple(dict.fromkeys(
            source.origin for source in sources if source.origin
        )))
        return self


class RetrieveStep(Step):
    sources: list[Source] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_sources(self) -> RetrieveStep:
        if any(source.producer is not None for source in self.sources):
            raise ValueError("Source.producer is permitted only in ConfirmStep voices")
        return self


class RecencyPlacement(NamedTuple):
    """Position of a recency operation relative to its discovery occurrence."""

    count: int
    after: int | None


class RetrievePopulationStep(RetrieveStep):
    _recency: RecencyPlacement | None = PrivateAttr(default=None)
    op: Literal["population"] = "population"
    entity: Literal["event"] | None = None
    name: NonEmptyStr | None = None
    target: TargetSelector | None = None
    where: Predicate | None = None

    @model_serializer(mode="wrap")
    def omit_default_entity(self, handler):
        data = handler(self)
        if self.entity is None:
            data.pop("entity", None)
        return data

    @property
    def recency(self) -> RecencyPlacement | None:
        return self._recency

    @property
    def cone(self) -> Cone | None:
        return next((node.region for node in conjuncts(self.where)
                     if isinstance(node, SpatialRelation) and isinstance(node.region, Cone)
                     and isinstance(node.region.center, Position)), None)

    @property
    def interval(self) -> TemporalRelation | None:
        return next((interval for node in conjuncts(self.where)
                     if (interval := temporal_relation(node)) is not None
                     and not any(bound is not None and bound.anchor.kind == "previous_run"
                                 for bound in (interval.start, interval.end))), None)

    @property
    def semantic_type(self) -> str:
        return "measurement" if self.target and self.target.kind == "alert" else "summary"

    @model_validator(mode="after")
    def validate_population(self) -> RetrievePopulationStep:
        if self.target is not None and self.target.kind not in {"object", "alert", "event"}:
            raise ValueError("population target kind must be 'object', 'alert' or 'event'")
        if not self.sources and self.target is None and self.where is None:
            raise ValueError("population requires at least one of sources, target and where")
        return self


class EnrichStep(RetrieveStep):
    target: TargetSelector | None = None
    required_components: tuple[SemanticReference, ...] = ()
    evidence_for: Annotated[StrictInt, Field(ge=0)] | None = None
    where: Predicate | None = None

    @model_serializer(mode="wrap")
    def serialize_evidence_options(self, handler):
        data = handler(self)
        if not self.required_components:
            data.pop("required_components", None)
        if self.evidence_for is None:
            data.pop("evidence_for", None)
        return data

    @model_validator(mode="after")
    def validate_components(self) -> EnrichStep:
        validate_required_components(getattr(self, "op", ""), self.required_components, self.sources)
        return self


class RetrieveSummaryStep(EnrichStep):
    op: Literal["get_summary"] = "get_summary"


class RetrieveMeasurementStep(EnrichStep):
    op: Literal["get_measurement"] = "get_measurement"


class RetrieveLightcurveStep(EnrichStep):
    op: Literal["get_lightcurve"] = "get_lightcurve"
    bands: list[NonEmptyStr] | None = None


class RetrieveCrossmatchStep(EnrichStep):
    op: Literal["get_crossmatch"] = "get_crossmatch"
    catalog: NonEmptyStr | None = None
    radius: PositiveFloat | None = None


class RetrieveCutoutStep(EnrichStep):
    op: Literal["get_cutout"] = "get_cutout"
    format: NonEmptyStr | None = None
    size: PositiveFloat | None = None


class RetrieveForcedPhotometryStep(EnrichStep):
    op: Literal["get_forced_photometry"] = "get_forced_photometry"
    bands: list[NonEmptyStr] | None = None


class RetrieveClassificationStep(EnrichStep):
    op: Literal["get_classification"] = "get_classification"
    classifier: NonEmptyStr | None = None


class RetrieveSpectrumStep(EnrichStep):
    op: Literal["get_spectrum"] = "get_spectrum"


class RetrieveDataProductStep(EnrichStep):
    op: Literal["get_data_product"] = "get_data_product"
    product_type: NonEmptyStr | None = None


class MonitorStep(RetrieveStep):
    op: Literal["monitor"] = "monitor"
    mode: Literal["live", "batch"]
    interval: Annotated[timedelta, Field(gt=timedelta(0))] | None = None

    @model_validator(mode="after")
    def validate_interval(self) -> MonitorStep:
        if (self.mode == "batch") != (self.interval is not None):
            raise ValueError("only monitor batch takes a positive interval")
        return self


class PruneStep(Step):
    op: Literal["prune"] = "prune"
    where: Predicate


class ConfirmStep(Step):
    op: Literal["confirm"] = "confirm"
    voices: list[Source]
    target: TargetSelector | None = None
    where: Predicate | None = None
    required_agreement: Annotated[StrictInt, Field(ge=1)] = 1

    @model_validator(mode="after")
    def validate_quorum(self) -> ConfirmStep:
        distinct = {(voice.broker, voice.producer) for voice in self.voices}
        if self.required_agreement > len(distinct):
            raise ValueError("required_agreement cannot exceed the distinct voice count")
        return self


class RecencyStep(Step):
    op: Literal["latest"] = "latest"
    count: Annotated[StrictInt, Field(gt=0)]


class MatchStep(Step):
    _counterpart: RetrievePopulationStep | None = PrivateAttr(default=None)
    _candidate_origins: tuple[str, ...] = PrivateAttr(default=())
    op: Literal["match"] = "match"
    name: NonEmptyStr | None = None
    bindings: Annotated[list[Binding], Field(min_length=2)]
    where: Predicate

    pairwise: bool = False

    @property
    def binds_measurement_extremum(self) -> bool:
        return self.pairwise and any(binding.element is not None for binding in self.bindings)

    @model_serializer(mode="wrap")
    def serialize_match(self, handler):
        data = handler(self)
        if not self.pairwise:
            data.pop("pairwise", None)
        return data

    @field_validator("bindings")
    @classmethod
    def distinct_names(cls, bindings: list[Binding]) -> list[Binding]:
        if len({binding.alias or binding.set for binding in bindings}) != len(bindings):
            raise ValueError("match binding names must be distinct")
        return bindings


class DeriveStep(Step):
    method: NonEmptyStr
    target: TargetSelector | None = None
    window: TemporalRelation | None = None


class DeriveLightcurveStep(DeriveStep):
    op: Literal["lightcurve"] = "lightcurve"
    bands: list[NonEmptyStr] | None = None


class DeriveColorMagnitudeStep(DeriveStep):
    op: Literal["color_magnitude"] = "color_magnitude"
    color: NonEmptyStr
    magnitude_field: NonEmptyStr
    max_time_delta: timedelta = timedelta(0)

    validate_max_time_delta = field_validator("max_time_delta")(_require_non_negative_delta)


class DeriveColorColorStep(DeriveStep):
    op: Literal["color_color"] = "color_color"
    color_x: NonEmptyStr
    color_y: NonEmptyStr
    max_time_delta: timedelta = timedelta(0)

    validate_max_time_delta = field_validator("max_time_delta")(_require_non_negative_delta)

    @model_validator(mode="after")
    def validate_colors(self) -> DeriveColorColorStep:
        if self.color_x == self.color_y:
            raise ValueError("color_x and color_y must be distinct")
        return self


class AnalyzeStep(Step):
    target: TargetSelector | None = None


class MethodAnalysisStep(AnalyzeStep):
    op: Literal["analyze"] = "analyze"
    method: NonEmptyStr
    params: dict[str, Any] = Field(default_factory=dict)
    window: TemporalRelation | None = None


class ClassifyStep(AnalyzeStep):
    op: Literal["classify"] = "classify"
    method: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    window: TemporalRelation | None = None


class AggregateStep(AnalyzeStep):
    op: Literal["aggregate"] = "aggregate"
    method: NonEmptyStr | None = None
    field: NonEmptyStr | None = None
    group_by: list[NonEmptyStr] | None = None


class CompareStep(AnalyzeStep):
    op: Literal["compare"] = "compare"
    comparison_target: NonEmptyStr | None = None
    method: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class UtilityScoreStep(AnalyzeStep):
    op: Literal["utility_score"] = "utility_score"
    method: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class ActionStep(Step):
    """A step that acts outside the workflow."""


class FollowupRequestStep(ActionStep):
    op: Literal["followup_request"] = "followup_request"
    target: TargetSelector | None = None
    request_type: NonEmptyStr
    facility: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class NotifyStep(ActionStep):
    op: Literal["notify"] = "notify"
    channel: NonEmptyStr
    recipient: NonEmptyStr | None = None
    message: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class ExportStep(ActionStep):
    op: Literal["export"] = "export"
    destination: NonEmptyStr | None = None
    format: NonEmptyStr | None = None


StepUnion = Annotated[
    RetrievePopulationStep | RetrieveSummaryStep | RetrieveMeasurementStep
    | RetrieveLightcurveStep | RetrieveCrossmatchStep | RetrieveCutoutStep
    | RetrieveForcedPhotometryStep | RetrieveClassificationStep
    | RetrieveSpectrumStep | RetrieveDataProductStep | MonitorStep
    | PruneStep | ConfirmStep | RecencyStep | MatchStep
    | DeriveLightcurveStep | DeriveColorMagnitudeStep | DeriveColorColorStep
    | MethodAnalysisStep | ClassifyStep | AggregateStep | CompareStep | UtilityScoreStep
    | FollowupRequestStep | NotifyStep | ExportStep,
    Field(discriminator="op"),
]


def retrieval_sources(step: Step) -> tuple[Source, ...]:
    if isinstance(step, ConfirmStep):
        return tuple(step.voices)
    if isinstance(step, MatchStep) and step._counterpart is not None:
        return tuple(step._counterpart.sources)
    if isinstance(step, PruneStep) and step.native_query is not None:
        return tuple({(query.source.broker, query.source.origin): query.source
                      for query in step.native_queries}.values())
    if isinstance(step, RetrieveStep):
        return tuple(step.sources)
    return ()


def is_lookup(step: Step) -> bool:
    return isinstance(step, RetrievePopulationStep) and step.target is not None


def is_search(step: Step) -> bool:
    return isinstance(step, RetrievePopulationStep) and step.target is None


def is_cone(step: Step) -> bool:
    return is_search(step) and step.cone is not None


def recipe_op(step: Step) -> str:
    """Select a registered route for a population's mode of acquisition."""
    if is_lookup(step):
        return "lookup"
    if is_search(step):
        if step.cone is not None:
            return "cone_search"
        return "sql_query" if is_sql_search(step) else "semantic_search"
    return step.op


def is_semantic_search(step: Step) -> bool:
    return is_search(step) and step.cone is None and not is_sql_search(step)


def endpoint_time_context(step: Step):
    from alertissimo.data_layer.transforms.temporal import interval_context

    if isinstance(step, RetrievePopulationStep):
        return interval_context(step.interval)
    return interval_context(getattr(step, "window", None))


def with_condition(step: RetrievePopulationStep, condition: Predicate | None) -> RetrievePopulationStep:
    routing = tuple(node for node in conjuncts(step.where)
                    if isinstance(node, (NativeQuery, SpatialRelation)) or temporal_relation(node) is not None)
    return step.model_copy(update={"where": and_predicates((*routing, condition))})


def is_sql_search(step: Step) -> bool:
    return (is_search(step) and step.native_query is not None and step.native_query.form == "query"
            and re.match(r"\s*(?:select|with)\b", step.native_query.text, flags=re.IGNORECASE) is not None)


def cone_population(*, sources, ra: float, dec: float, radius: float) -> RetrievePopulationStep:
    from .operations import Quantity

    return RetrievePopulationStep(sources=list(sources), where=SpatialRelation(
        subject=Subject(grain="object"),
        region=Cone(center=Position(ra=ra, dec=dec), radius=Quantity(value=radius, unit="arcsec")),
    ))


def filters_retrieved_population(step: Step) -> bool:
    """Apply native text to acquired identities when the retrieval is already bounded."""
    query = step.native_query
    return query is not None and query.form == "query" and (
        isinstance(step, EnrichStep) or isinstance(step, RetrievePopulationStep)
        and (step.target is not None or step.cone is not None or step.interval is not None)
    )


def without_native_queries(step: RetrieveStep) -> RetrieveStep:
    return step.model_copy(update={"where": and_predicates(tuple(
        node for node in conjuncts(step.where) if not isinstance(node, NativeQuery)
    ))})
