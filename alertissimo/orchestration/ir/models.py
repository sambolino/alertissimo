"""Declarative, provider-independent orchestration intermediate representation.

The inheritance tree is intentionally part of the IR vocabulary: it records whether
an operation discovers, retrieves, derives, analyzes, or acts. These distinctions
remain semantic even if a future planner can execute several operations with one
provider request.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_serializer, model_validator

from alertissimo.data_layer.semantic_model.semantic_paths import (
    ALERCE_CATSHTM_CATALOGUE_VERSION, FINK_RUBIN_PHOTOZ_VERSION, RUBIN_FORCED_IMAGE_VERSION,
)

from .predicates import Predicate, SemanticReference


NonEmptyStr = Annotated[str, Field(min_length=1, pattern=r".*\S.*")]
PositiveFloat = Annotated[float, Field(gt=0)]
CONTEST_QUANTIFIER_VERSION = 31
CONTEST_EVERY_VERSION = 32
SUMMARY_RETRIEVAL_VERSION = 37
WITH_AND_COUNT_VERSION = 38
FIXED_BAND_VALIDATION_VERSION = 40
DELIVERY_LANGUAGE_VERSION = 41
UNIT_LITERAL_VERSION = 43
VALUE_QUANTIFICATION_VERSION = 44
CLAUSE_CONDITION_VERSION = 45
CURRENT_DSL_VERSION = CLAUSE_CONDITION_VERSION
LIGHTCURVE_DERIVATION_METHOD = "photometry_v1"
LIGHTCURVE_DERIVATION_ARRAYS = frozenset({"points", "forced_photometry_points", "magnitude_rate_points", "color_points"})


class IRModel(BaseModel):
    """Common configuration for immutable-in-shape IR value objects."""

    model_config = ConfigDict(extra="forbid")


class Source(IRModel):
    """Optional constraints on the execution source selected by a planner."""

    broker: NonEmptyStr | None = None
    origin: NonEmptyStr | None = None
    producer: NonEmptyStr | None = None

    @model_serializer(mode="wrap")
    def serialize_source(self, handler):
        data = handler(self)
        if self.producer is None:
            data.pop("producer", None)
        return data

    @model_validator(mode="after")
    def require_constraint(self) -> Source:
        if self.broker is None and self.origin is None:
            raise ValueError("source requires at least one of broker or origin")
        if self.producer is not None and self.broker is None:
            raise ValueError("a classifier producer source requires an explicit broker")
        return self


class TimeContext(IRModel):
    """Declarative temporal intent, without choosing a provider query.

    For candidate discovery, detection (the default) means at least one detection
    in the interval; first/last refer to the source's earliest/latest detection.
    Selecting candidates never restricts their returned measurements.
    """

    mode: Literal["detection", "first", "last"] = "detection"
    window: timedelta | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    relative_to: NonEmptyStr | None = None
    offset: timedelta | None = None
    sampling: NonEmptyStr | None = None

    @model_validator(mode="after")
    def validate_range(self) -> TimeContext:
        if self.start_time is not None and self.end_time is not None:
            try:
                invalid = self.start_time > self.end_time
            except TypeError as exc:
                raise ValueError("start_time and end_time must use compatible timezones") from exc
            if invalid:
                raise ValueError("start_time must be before or equal to end_time")
        return self


class Step(IRModel):
    """Common source constraints shared by canonical Alertissimo operations."""

    sources: list[Source] = Field(default_factory=list)

    @model_validator(mode="after")
    def collection_predicate_scope(self):
        from .predicates import validate_collection_predicate
        if getattr(self, "op", None) != "confirm" and any(source.producer is not None for source in self.sources):
            raise ValueError("Source.producer is permitted only in ConfirmStep sources")
        predicate = getattr(self, "predicate", None)
        if predicate is not None:
            validate_collection_predicate(predicate, origins=tuple(
                dict.fromkeys(source.origin for source in self.sources if source.origin)))
        return self


TargetKind = Literal["object", "alert", "source", "detection"]


class TargetSelector(IRModel):
    """Explicit selection of one or more entities in an optional namespace."""

    ids: list[NonEmptyStr] = Field(min_length=1)
    kind: TargetKind | None = None

    @field_validator("ids")
    @classmethod
    def reject_duplicate_ids(cls, ids: list[str]) -> list[str]:
        if len(set(ids)) != len(ids):
            raise ValueError("ids must not contain duplicates")
        return ids


class LookupStep(Step):
    """Resolve already-known identifiers rather than discover by constraints.

    The explicit target kind is part of the semantic intent: object identifiers
    must never be guessed to be alert identifiers (or vice versa) from their text.
    Lookup remains outside SearchStep because it materializes named entities rather
    than discovering candidates through scientific constraints.
    """

    op: Literal["lookup"] = "lookup"
    target: TargetSelector
    selection: SearchSelection | None = None

    @model_serializer(mode="wrap")
    def serialize_lookup(self, handler):
        data = handler(self)
        if self.selection is None:
            data.pop("selection", None)
        return data

    @model_validator(mode="after")
    def require_lookup_target_kind(self) -> "LookupStep":
        if self.target.kind not in {"object", "alert"}:
            raise ValueError("lookup target kind must be 'object' or 'alert'")
        return self


class SearchSelection(IRModel):
    """Selection semantics attached to candidate discovery, not a separate step.

    ``latest`` means the N candidates with greatest summary.time.last_mjd in the
    semantic candidate universe, after predicates and object consolidation.
    Equal timestamps use (origin, object_id) ascending as a deterministic tie break.
    A planner may push limits/order into provider parameters when equivalent, but
    must preserve global semantics when several sources participate.

    ``after_step`` names the initial evidence Filter, or in version 5 the final
    initial Confirm occurrence, that must finish before selection.
    Recency still belongs to the discovery Step;
    later enrichment never supplies ranking values. None selects at discovery.
    """

    latest: Annotated[int, Field(gt=0)] | None = None
    after_step: Annotated[int, Field(ge=0, strict=True)] | None = None

    @model_validator(mode="after")
    def require_selector(self) -> SearchSelection:
        if self.latest is None:
            raise ValueError("search selection requires at least one selector")
        return self


class ProviderSelection(IRModel):
    """An opaque candidate source using text supplied to one broker."""

    kind: Literal["native", "topic"]
    text: str = Field(min_length=1)
    broker: str | None = None

    @model_serializer(mode="wrap")
    def serialize_selection(self, handler):
        data = handler(self)
        if self.broker is None:
            data.pop("broker", None)
        return data

    @field_validator("text")
    @classmethod
    def require_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("provider selection requires non-empty text")
        return value


class SearchStep(Step):
    """Conceptual base for provider/capability discovery of SemanticRecords.

    ``predicate`` is the canonical ontology-grounded first-pass condition. It says
    what must be true, not where it is evaluated. A planner may realize some or all
    of it as endpoint input constraints and keep the remainder for post-normalization
    pruning. ``criteria`` remains for non-predicate search semantics that are not yet
    modeled by dedicated fields. A provider selection supplies the initial
    candidates verbatim. Its local predicates belong to a subsequent filter.
    """

    semantic_type: NonEmptyStr
    predicate: Predicate | None = None
    criteria: dict[str, Any] = Field(default_factory=dict)
    selection: SearchSelection | None = None
    provider_selection: ProviderSelection | None = None

    @model_serializer(mode="wrap")
    def serialize_search(self, handler):
        data = handler(self)
        if self.provider_selection is None:
            data.pop("provider_selection", None)
        return data


class SemanticSearchStep(SearchStep):
    """Discover SemanticRecords through semantic predicates or criteria."""

    op: Literal["semantic_search"] = "semantic_search"
    time_context: TimeContext | None = None


class ConeSearchStep(SearchStep):
    """Discover records in a cone (RA/Dec degrees, radius arcseconds)."""

    op: Literal["cone_search"] = "cone_search"
    ra: Annotated[float, Field(ge=0, lt=360)]
    dec: Annotated[float, Field(ge=-90, le=90)]
    radius: PositiveFloat
    magnitude_limit: float | None = None
    time_context: TimeContext | None = None


class SqlQueryStep(SearchStep):
    """Discover a declared record family using a provider's SQL-like capability."""

    op: Literal["sql_query"] = "sql_query"
    query: NonEmptyStr


class FilterStep(Step):
    """Reduce data already present in the current working context.

    ``predicate`` uses exactly the same semantic language as SearchStep. The
    distinction is lifecycle: FilterStep acts on already materialized context,
    whereas SearchStep defines candidate discovery. ``criteria`` is retained only
    for non-predicate legacy/internal filter details. Empty FilterStep instances
    remain valid for backward-compatible internal/local-step construction; the
    user-facing DSL independently requires an actual filter condition.
    """

    op: Literal["filter"] = "filter"
    predicate: Predicate | None = None
    criteria: dict[str, Any] = Field(default_factory=dict)
    provider_selection: ProviderSelection | None = None

    @model_serializer(mode="wrap")
    def serialize_filter(self, handler):
        data = handler(self)
        if self.provider_selection is None:
            data.pop("provider_selection", None)
        return data


class GetStep(Step):
    """Conceptual base for retrieving already-existing information or evidence.

    Get operations obtain a semantic record, product, or assertion from an
    available source. They do not compute a new Alertissimo result locally and do
    not request that a facility generate a new observation or product.
    """

    target: TargetSelector | None = None
    required_components: tuple[SemanticReference, ...] = ()
    # Only scheduler-added acquisition may degrade to unknown per candidate.
    evidence_for: Annotated[StrictInt, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def valid_required_components(self):
        if not self.required_components:
            return self
        from .predicates import _collection_paths
        if len(set(self.required_components)) != len(self.required_components):
            raise ValueError("required components must be duplicate-free")
        noun = getattr(self, "op", "").removeprefix("get_")
        for component in self.required_components:
            from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
            head = component.qualified_record_type
            qualified = (head if "@" in head else head + "@dsl") + "." + component.field_path
            reject_renamed_output_path(head + "." + component.field_path)
            if (component.semantic_type != noun or not component.field_path
                or not _collection_paths().is_valid(qualified)):
                raise ValueError(f"unknown component {component!r} under {noun!r}")
            if self.sources and component.channel is not None and all(
                source.broker not in (None, component.channel) for source in self.sources
            ):
                raise ValueError("component selector is outside the retrieval sources")
        return self

    @model_serializer(mode="wrap")
    def serialize_required_components(self, handler):
        data = handler(self)
        if not self.required_components:
            data.pop("required_components", None)
        if self.evidence_for is None:
            data.pop("evidence_for", None)
        return data


class GetSummaryStep(GetStep):
    """Retrieve broker summary material for the selected objects."""

    op: Literal["get_summary"] = "get_summary"


class GetMeasurementStep(GetStep):
    """Retrieve the broker's existing per-epoch observation records.

    Detections and supplied limits remain measurement records, distinct from
    lightcurve point arrays. Recipes may supplement these with existing forced
    photometry; neither this operation nor its name asserts completeness.
    """

    op: Literal["get_measurement"] = "get_measurement"


class GetLightcurveStep(GetStep):
    """Retrieve the available provider lightcurve evidence for selected objects.

    ``GetLightcurveStep`` is the semantic retrieval requested by surface
    ``with lightcurve``. It deliberately does not mean "call exactly one endpoint
    whose physical operation is named lightcurve". For the current v0.1 policy,
    the scientifically useful provider lightcurve is treated as the available
    photometric history, including forced-photometry measurements when a provider
    exposes them separately and its recipe declares a supplementary call compatible
    with the same target population.

    Consequently one semantic ``GetLightcurveStep`` may own more than one physical
    ``EndpointPlan``. For example Fink/LSST can be planned as its ordinary
    ``sources`` history plus its separate ``fp`` forced-photometry retrieval. This
    is an orchestration decomposition only: WorkflowIR still contains one semantic
    lightcurve requirement, and providers that already combine the evidence need
    only one physical execution.

    The public DSL keeps Portfolio nouns: ``with forced_photometry`` is not a
    standalone product. Explicit acquisition uses
    ``with lightcurve.forced_photometry_points`` (or the corresponding measurement
    component). GetStep.required_components makes every producing call within this
    product's own recipe required. The call may succeed empty; predicates select
    objects with actual supplied data separately.

    GetForcedPhotometryStep remains available for programmatic retrieval of
    existing data. Triggering new computation remains outside these Get operations.

    Without a required component, declared forced photometry stays supplementary. Its absence,
    incompatible target cardinality, or inability to prove compatibility
    must never make an otherwise satisfiable ``GetLightcurveStep`` unsupported.
    Constrained requests (currently ``bands`` or ``time_context``) require declared
    input translations on required calls; otherwise recipe planning is deferred.
    Optional calls lacking equivalent constraint handling are omitted.

    ``LightcurveStep`` is different: it constructs an Alertissimo-derived
    lightcurve locally from already available evidence.
    """

    op: Literal["get_lightcurve"] = "get_lightcurve"
    bands: list[NonEmptyStr] | None = None
    time_context: TimeContext | None = None


class GetCrossmatchStep(GetStep):
    """Retrieve an existing crossmatch result rather than perform association."""

    op: Literal["get_crossmatch"] = "get_crossmatch"
    catalog: NonEmptyStr | None = None
    radius: PositiveFloat | None = None


class GetCutoutStep(GetStep):
    op: Literal["get_cutout"] = "get_cutout"
    format: NonEmptyStr | None = None
    size: PositiveFloat | None = None


class GetForcedPhotometryStep(GetStep):
    """Retrieve existing forced photometry without requesting its generation.

    This provider-facing IR operation is intentionally retained even though forced
    photometry is not currently a standalone public DSL product. The ordinary DSL
    paths are ``with lightcurve`` and its required component form; see
    ``GetLightcurveStep`` for the supplementation policy. Generation belongs to
    ``FollowupRequestStep`` because it causes a new product.
    """

    op: Literal["get_forced_photometry"] = "get_forced_photometry"
    bands: list[NonEmptyStr] | None = None
    time_context: TimeContext | None = None


class GetClassificationStep(GetStep):
    """Retrieve an existing classification assertion from an optional classifier."""

    op: Literal["get_classification"] = "get_classification"
    classifier: NonEmptyStr | None = None


class GetSpectrumStep(GetStep):
    op: Literal["get_spectrum"] = "get_spectrum"
    time_context: TimeContext | None = None


class GetDataProductStep(GetStep):
    op: Literal["get_data_product"] = "get_data_product"
    product_type: NonEmptyStr | None = None


class DeriveStep(Step):
    """Locally construct a semantic product from already-normalized Portfolio data.

    Derivations do not select or call provider endpoints. They run only after
    provider execution and normalization have produced Portfolio material, and
    complement those Portfolios with newly produced semantic records.
    """

    target: TargetSelector | None = None


class LightcurveStep(DeriveStep):
    """Produce an Alertissimo-derived lightcurve from available evidence.

    The fixed photometry_v1 method derives separate broker-local products from
    already retrieved lightcurves. It never acquires material, pools brokers, or
    modifies source records. The method is opt-in through the existing operation.
    """

    op: Literal["lightcurve"] = "lightcurve"
    bands: list[NonEmptyStr] | None = None
    time_context: TimeContext | None = None


def _require_non_negative_delta(value: timedelta) -> timedelta:
    if value < timedelta(0):
        raise ValueError("max_time_delta must be non-negative")
    return value


class ColorMagnitudeStep(DeriveStep):
    """Construct a non-temporal color-magnitude relation from Portfolio evidence."""

    op: Literal["color_magnitude"] = "color_magnitude"
    color: NonEmptyStr
    magnitude_field: NonEmptyStr
    max_time_delta: timedelta = timedelta(0)

    @field_validator("max_time_delta")
    @classmethod
    def validate_max_time_delta(cls, value: timedelta) -> timedelta:
        return _require_non_negative_delta(value)


class ColorColorStep(DeriveStep):
    """Construct a non-temporal color-color relation from Portfolio evidence."""

    op: Literal["color_color"] = "color_color"
    color_x: NonEmptyStr
    color_y: NonEmptyStr
    max_time_delta: timedelta = timedelta(0)

    @field_validator("max_time_delta")
    @classmethod
    def validate_max_time_delta(cls, value: timedelta) -> timedelta:
        return _require_non_negative_delta(value)

    @model_validator(mode="after")
    def require_distinct_colors(self) -> "ColorColorStep":
        if self.color_x == self.color_y:
            raise ValueError("color_x and color_y must be distinct")
        return self


class MatchStep(Step):
    """Locally perform a scientific association/matching operation.

    Match asks whether astronomical entities or records are spatially, temporally,
    probabilistically, or otherwise associated. It differs from GetCrossmatchStep,
    which retrieves somebody else's result, and from CompareStep, which asks how
    already-selected values or assertions agree or differ. Geometry and input-set
    models remain intentionally provisional pending the use-case census.

    An external ZTF/LSST source acquires counterpart cones from each candidate's
    summary position before the local association. Its provider receipts belong
    to this occurrence; it never fuses survey identities. Temporal matching stays
    deferred until object-level time anchors are defined.
    """

    op: Literal["match"] = "match"
    target: TargetSelector | None = None
    method: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class AnalyzeStep(Step):
    """Conceptual base for locally deriving analytical information from available data."""

    target: TargetSelector | None = None


class MethodAnalysisStep(AnalyzeStep):
    """Run a named open-vocabulary algorithm without an algorithm-specific Step class."""

    op: Literal["analyze"] = "analyze"
    method: NonEmptyStr
    params: dict[str, Any] = Field(default_factory=dict)
    time_context: TimeContext | None = None


class ClassifyStep(AnalyzeStep):
    """Run a classifier to produce a new classification, rather than retrieve one."""

    op: Literal["classify"] = "classify"
    method: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class AggregateStep(AnalyzeStep):
    """Compute aggregate or statistical information from available data."""

    op: Literal["aggregate"] = "aggregate"
    method: NonEmptyStr | None = None
    field: NonEmptyStr | None = None
    group_by: list[NonEmptyStr] | None = None


class CompareStep(AnalyzeStep):
    """Compare selected values, assertions, or representations for entities.

    Comparison measures difference or agreement; unlike MatchStep, it does not ask
    whether astronomical entities are scientifically associated. ``target`` selects
    entities, while ``comparison_target`` names the semantic comparison operand.
    """

    op: Literal["compare"] = "compare"
    comparison_target: NonEmptyStr | None = None
    method: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class UtilityScoreStep(AnalyzeStep):
    """Compute objective-relative candidate or program utility/prioritization.

    Examples include follow-up priority, scientific utility, observability-weighted
    target value, and telescope-time utility. This term explicitly does not mean a
    classifier or anomaly score, quality, significance, or an arbitrary numeric
    scientific measurement. Its ontology/session placement remains unresolved.
    """

    op: Literal["utility_score"] = "utility_score"
    method: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class ConfirmStep(Step):
    """Require corroboration from explicit broker/headline or classifier voices.

    Bare broker sources retain existence/proposition confirmation. An explicit
    producer source is one reviewed classifier assessment in the candidate survey.
    Several explicitly listed voices from one broker are not independent opinions.
    """

    op: Literal["confirm"] = "confirm"
    target: TargetSelector | None = None
    predicate: Predicate | None = None
    required_agreement: Annotated[int, Field(ge=1)] = 1

    @model_validator(mode="after")
    def validate_distinct_broker_quorum(self) -> "ConfirmStep":
        if not self.sources:
            return self
        explicit_brokers = [source.broker for source in self.sources if source.broker is not None]
        if len(explicit_brokers) != len(self.sources):
            return self
        distinct_voices = {(source.broker, source.producer) for source in self.sources}
        if self.required_agreement > len(distinct_voices):
            label = "voice" if any(source.producer is not None for source in self.sources) else "broker"
            raise ValueError(
                f"required_agreement cannot exceed the distinct explicit {label} count"
            )
        return self


class MonitorStep(Step):
    """Monitor a semantic stream; transport mechanisms such as Kafka are not IR operations."""

    op: Literal["monitor"] = "monitor"
    stream: NonEmptyStr | None = None
    criteria: dict[str, Any] = Field(default_factory=dict)
    time_context: TimeContext | None = None
    mode: Literal["live", "batch"] | None = None
    interval: Annotated[timedelta, Field(gt=timedelta(0))] | None = None

    @model_validator(mode="after")
    def check_interval(self) -> MonitorStep:
        if (self.mode == "batch") != (self.interval is not None):
            raise ValueError("only monitor batch takes a positive interval")
        return self

    @model_serializer(mode="wrap")
    def serialize_monitor(self, handler):
        data = handler(self)
        for field in ("mode", "interval"):
            if getattr(self, field) is None:
                data.pop(field, None)
        return data


class ActionStep(Step):
    """Conceptual base for outward effects rather than retrieval or local analysis."""


class FollowupRequestStep(ActionStep):
    """Cause/request a new observation or product, unlike GetStep retrieval."""

    op: Literal["followup_request"] = "followup_request"
    target: TargetSelector | None = None
    request_type: NonEmptyStr
    facility: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class NotifyStep(ActionStep):
    """Send a notification using the result digest when no message is supplied."""

    op: Literal["notify"] = "notify"
    channel: NonEmptyStr
    recipient: NonEmptyStr | None = None
    message: NonEmptyStr | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class ExportStep(ActionStep):
    """Export the result using the format's default destination when omitted."""

    op: Literal["export"] = "export"
    destination: NonEmptyStr | None = None
    format: NonEmptyStr | None = None


StepUnion = Annotated[
    LookupStep | SemanticSearchStep | ConeSearchStep | SqlQueryStep | FilterStep
    | GetSummaryStep | GetMeasurementStep | GetLightcurveStep | GetCrossmatchStep | GetCutoutStep
    | GetForcedPhotometryStep | GetClassificationStep | GetSpectrumStep
    | GetDataProductStep | LightcurveStep | ColorMagnitudeStep | ColorColorStep
    | MatchStep | MethodAnalysisStep | ClassifyStep | AggregateStep | CompareStep
    | UtilityScoreStep | ConfirmStep | MonitorStep | FollowupRequestStep
    | NotifyStep | ExportStep,
    Field(discriminator="op"),
]


class WorkflowIR(IRModel):
    """An ordered collection of canonical operations, with no execution state."""

    steps: list[StepUnion]
    name: NonEmptyStr | None = None
    description: NonEmptyStr | None = None
    dsl_version: Annotated[StrictInt, Field(ge=1)] = CURRENT_DSL_VERSION

    def __init__(self, **data: Any) -> None:
        # New programmatic workflows use today's language contract. Loading an
        # unversioned serialized dictionary is handled separately below.
        data.setdefault("dsl_version", CURRENT_DSL_VERSION)
        super().__init__(**data)

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        schema = handler(source)
        # Deserialization must bypass the construction default, including when
        # WorkflowIR is nested inside another model or a TypeAdapter.
        # Model validators can wrap the model schema. Set the flag on the model,
        # while returning the complete schema so those validators still run.
        model_schema = schema
        while model_schema["type"] in {"function-before", "function-after", "function-wrap"}:
            model_schema = model_schema["schema"]
        if model_schema["type"] != "model":
            raise TypeError("WorkflowIR core schema must contain a model")
        model_schema["custom_init"] = False
        return schema

    @model_validator(mode="after")
    def collection_contract(self):
        from .predicates import (
            contains_collection_predicate, contains_unit_literal, uses_extended_count_scope,
            uses_value_quantification, validate_collection_predicate,
        )
        origins = tuple(dict.fromkeys(source.origin for step in self.steps[:1]
                                      for source in step.sources if source.origin))
        for index, step in enumerate(self.steps):
            if self.dsl_version < CLAUSE_CONDITION_VERSION and (
                isinstance(step, FilterStep) and step.provider_selection is not None
                or isinstance(step, LookupStep) and step.selection is not None
                or isinstance(step, SearchStep) and step.provider_selection is not None
                and step.provider_selection.broker is not None
            ):
                raise ValueError("broker-qualified or filtered provider selections require dsl_version 45")
            if self.dsl_version < DELIVERY_LANGUAGE_VERSION and (
                isinstance(step, SearchStep) and step.provider_selection is not None
                or isinstance(step, MonitorStep) and step.mode is not None
                or isinstance(step, ExportStep) and step.destination is None
                or isinstance(step, NotifyStep) and step.message is None
            ):
                raise ValueError("provider selections and delivery clauses require dsl_version 41")
            if isinstance(step, SearchStep) and step.provider_selection is not None:
                if index != 0:
                    raise ValueError("provider selection must be the initial candidate source")
                if step.predicate is not None:
                    raise ValueError("predicates after a provider selection must be in a local filter")
            if isinstance(step, GetSummaryStep) and self.dsl_version < SUMMARY_RETRIEVAL_VERSION:
                raise ValueError("summary retrieval requires version 37; recompile from its DSL text")
            if isinstance(step, GetMeasurementStep) and self.dsl_version < 3:
                raise ValueError("measurement retrieval requires dsl_version 3")
            if isinstance(step, GetStep) and step.required_components and self.dsl_version < 3:
                raise ValueError("required components require dsl_version 3")
            predicate = getattr(step, "predicate", None)
            if self.dsl_version < UNIT_LITERAL_VERSION and contains_unit_literal(predicate):
                raise ValueError("unit literals require dsl_version 43")
            if predicate is not None and contains_collection_predicate(predicate):
                if self.dsl_version < VALUE_QUANTIFICATION_VERSION and uses_value_quantification(predicate):
                    raise ValueError("value quantification requires dsl_version 44")
                if self.dsl_version < 2:
                    raise ValueError("collection predicates require dsl_version 2")
                if self.dsl_version < WITH_AND_COUNT_VERSION and uses_extended_count_scope(predicate):
                    raise ValueError(f"this count condition requires version {WITH_AND_COUNT_VERSION}; recompile from its DSL text")
                validate_collection_predicate(predicate, origins=origins)
                # Product/array ambiguity depends on provider declarations and is
                # checked by orchestration validation, not provider-independent IR.
        return self

    @model_validator(mode="after")
    def fixed_band_contract(self):
        from .predicates import _collection_paths, iter_semantic_references

        origins = tuple(dict.fromkeys(source.origin for step in self.steps[:1]
                                      for source in step.sources if source.origin))
        paths = None
        for step in self.steps:
            references = list(getattr(step, "required_components", ()))
            if predicate := getattr(step, "predicate", None):
                references.extend(iter_semantic_references(predicate))
            for reference in references:
                if not reference.field_path:
                    continue
                paths = paths or _collection_paths()
                try:
                    paths.validate_fixed_bands(
                        reference.qualified_record_type + "." + reference.field_path, origins,
                    )
                except ValueError as error:
                    if self.dsl_version < FIXED_BAND_VALIDATION_VERSION:
                        raise ValueError(
                            f"{error}. Fixed-band validation changed in version "
                            f"{FIXED_BAND_VALIDATION_VERSION}; recompile from its DSL text"
                        ) from error
                    raise
        return self

    @model_validator(mode="after")
    def initial_evidence_contract(self):
        population = None
        for index, step in enumerate(self.steps):
            if isinstance(step, (SearchStep, LookupStep)):
                population = index
            if not isinstance(step, GetStep) or step.evidence_for is None:
                continue
            if self.dsl_version < 4:
                raise ValueError("initial evidence requires dsl_version 4")
            target = step.evidence_for
            if not index < target < len(self.steps) or not isinstance(self.steps[target], FilterStep):
                raise ValueError("evidence_for must reference a later Filter in the same workflow")
            if (population is None or self.steps[target].predicate is None or step.target is not None
                or (self.dsl_version < CLAUSE_CONDITION_VERSION or not isinstance(step, GetSummaryStep))
                and any(not isinstance(item, GetStep) for item in self.steps[population + 1:target])):
                raise ValueError("evidence_for must serve the first initial-condition Filter of its population")
        return self

    @model_validator(mode="after")
    def selection_meaning_contract(self):
        if (self.dsl_version < 5
            and any(isinstance(step, ConfirmStep) for step in self.steps)
            and any(isinstance(step, SearchStep) and step.selection is not None
                    for step in self.steps)):
            raise ValueError(
                "this workflow's meaning changed in version 5; recompile from its DSL text"
            )
        return self

    @model_validator(mode="after")
    def native_classification_meaning_contract(self):
        from alertissimo.data_layer.runtime.classification_headline import headline_reference, native_classification_reference
        from .predicates import iter_semantic_references
        for step in self.steps:
            predicate = getattr(step, "predicate", None)
            references = tuple(iter_semantic_references(predicate)) if predicate is not None else ()
            references += tuple(getattr(step, "required_components", ()))
            if self.dsl_version < 6 and any(native_classification_reference(reference) or (
                headline_reference(reference) and reference.field_path in {"best.policy_digest", "best.evidence_digest"}
            ) or (
                reference.semantic_type == "classification" and reference.producer not in (None, "headline")
                and reference.field_path == "best"
            ) for reference in references):
                raise ValueError(
                    "this workflow's meaning changed in version 6; recompile from its DSL text"
                )
            if self.dsl_version >= 6 and any(native_classification_reference(reference)
                                            and reference.channel is None for reference in references):
                raise ValueError("native classification interpretation requires classification@producer:broker")
        return self

    @model_validator(mode="after")
    def producer_voice_contract(self):
        for step in self.steps:
            if not any(source.producer is not None for source in step.sources):
                continue
            if not isinstance(step, ConfirmStep):
                raise ValueError("Source.producer is permitted only in ConfirmStep sources")
            if self.dsl_version < 7:
                raise ValueError(
                    "this workflow's meaning changed in version 7; recompile from its DSL text"
                )
        return self

    @model_validator(mode="after")
    def crossmatch_qualifier_meaning_contract(self):
        if self.dsl_version >= 14:
            return self
        # Historical compatibility only: current provider selection belongs to
        # declarations/planning. Never silently resolve these old identifiers.
        from .predicates import iter_semantic_references
        retired = {
            "gaia": {(b, o) for b in ("antares", "fink", "lasair") for o in ("ztf", "lsst")
                     if (b, o) != ("fink", "ztf")},
            "gaia_variability": {(b, o) for b in ("antares", "fink") for o in ("ztf", "lsst")
                                 if (b, o) != ("fink", "lsst")},
            "bailer_jones": {("antares", "ztf")},
            "twomass": {(b, o) for b in ("antares", "lasair") for o in ("ztf", "lsst")
                        if (b, o) != ("antares", "lsst")},
            "panstarrs": {("lasair", o) for o in ("ztf", "lsst")},
            "legacydr8": {("fink", "lsst")},
            "milliquas": {("lasair", o) for o in ("ztf", "lsst")},
            "desi_legacy_survey": {("lasair", o) for o in ("ztf", "lsst")},
            "sdss": {("lasair", o) for o in ("ztf", "lsst")},
        }
        candidates = []
        material_pairs = set()
        for step in self.steps:
            if isinstance(step, (SearchStep, LookupStep)):
                candidates = step.sources
                material_pairs = set()
            origins = {source.origin for source in candidates if source.origin} or {"ztf", "lsst"}
            sources = step.sources or candidates
            pairs = {(source.broker, origin) for source in sources
                     for origin in ({source.origin} if source.origin else origins)}
            if not sources:
                pairs = {(broker, origin) for scope in retired.values() for broker, origin in scope}
            if isinstance(step, (SearchStep, LookupStep, GetStep)):
                material_pairs.update(pairs)
            reference_pairs = pairs if step.sources else material_pairs or pairs
            references = tuple(iter_semantic_references(step.predicate)) if getattr(step, "predicate", None) else ()
            references += tuple(getattr(step, "required_components", ()))
            names = [(r.producer, {(r.channel, o) for o in origins} if r.channel else reference_pairs)
                     for r in references if r.semantic_type == "crossmatch"]
            if isinstance(step, GetCrossmatchStep) and step.catalog:
                names.append((step.catalog.lower(), pairs))
            if any(retired.get(name, set()) & scope for name, scope in names):
                raise ValueError("this workflow's crossmatch qualifier meaning changed in version 14; recompile from its DSL text")
        return self

    @field_validator("dsl_version")
    @classmethod
    def supported_dsl_version(cls, value: int) -> int:
        if value > CURRENT_DSL_VERSION:
            raise ValueError(f"DSL version {value} is newer than supported version {CURRENT_DSL_VERSION}")
        return value

    @model_validator(mode="before")
    @classmethod
    def legacy_version(cls, value: Any) -> Any:
        if isinstance(value, dict) and "dsl_version" not in value:
            return {**value, "dsl_version": 1}
        return value

    @model_validator(mode="before")
    @classmethod
    def fink_classification_meaning_contract(cls, value: Any) -> Any:
        """Refuse changed assertion ownership; completed receipts are not migrated."""
        from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
        from alertissimo.data_layer.runtime.classification_headline import HEADLINE_FIELDS

        if not isinstance(value, dict) or type(value.get('dsl_version', 1)) is not int or value.get('dsl_version', 1) >= 26:
            return value
        steps = value.get('steps')
        if not isinstance(steps, (list, tuple)):
            return value
        steps = [step.model_dump() if isinstance(step, BaseModel) else step for step in steps]
        sources = [source for step in steps if isinstance(step, dict) for source in step.get('sources') or ()]
        fink_possible = not sources or any(not isinstance(source, dict) or source.get('broker') in (None, 'fink') for source in sources)
        fink_lsst_possible = not sources or any(
            not isinstance(source, dict) or source.get('broker') in (None, 'fink') and source.get('origin') in (None, 'lsst')
            for source in sources
        )
        model_producers = {'random_forest_snia', 'snn', 'kilonova', 'microlensing',
                           'superluminous', 'anomaly_detection', 'cats'}

        def visit(node, collection=None):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict) or node.get('kind') == 'literal':
                return
            ref = node
            if node.get('kind') == 'element_reference' and isinstance(collection, dict):
                ref = {**collection, 'field_path': '.'.join(part for part in (
                    collection.get('field_path', ''), node.get('field_path', '')) if part)}
            noun, path = ref.get('semantic_type'), ref.get('field_path')
            producer, channel = ref.get('producer'), ref.get('channel')
            if (noun in {'classification', 'crossmatch'} and isinstance(path, str)
                and channel in (None, '*', 'fink') and (fink_possible or channel == 'fink')):
                head = noun + '@' + (producer or '*') + (':' + channel if channel is not None else '')
                reject_renamed_output_path(head + '.' + path, workflow_version=value.get('dsl_version', 1))
                if (noun == 'classification' and producer in model_producers
                    or noun == 'classification' and producer == 'sextractor' and path.startswith('contest.star.galaxy')
                    or noun == 'crossmatch' and producer in (None, '*', 'panstarrs') and path.startswith('classification.contest.star.galaxy')):
                    raise ValueError('Fink model producer paths require version 26; recompile from its DSL text')
                if noun == 'classification' and (
                    producer in (None, '*', 'fink') and (not path or path == 'assessment' or path.startswith('assessment.{output}'))
                    or producer in (None, '*') and fink_lsst_possible and (path == 'best' or path.startswith('best.')
                        and path not in {'best.value', 'best.score', 'best.rank', 'best.method', 'best.description'}
                        and not (producer is None and path in HEADLINE_FIELDS))
                ):
                    raise ValueError('Fink classification assertion ownership changed in version 26; recompile from its DSL text')
            if (noun == 'summary' and isinstance(path, str) and (path == 'feature' or path.startswith('feature.'))
                and channel in (None, '*', 'fink') and (fink_possible or channel == 'fink')):
                raise ValueError('Fink feature relocations require version 26; recompile from its DSL text')
            if node.get('kind') == 'aggregate':
                collection_ref = node.get('reference')
                if (node.get('function') == 'count' and isinstance(collection_ref, dict)
                    and collection_ref.get('semantic_type') == 'summary' and not collection_ref.get('field_path')
                    and collection_ref.get('channel') in (None, '*', 'fink') and fink_lsst_possible):
                    raise ValueError('Fink source-summary membership changed in version 26; recompile from its DSL text')
                visit(node.get('reference'))
                visit(node.get('condition'), node.get('reference'))
                return
            for key in ('predicate', 'reference', 'left', 'right', 'operand'):
                visit(node.get(key), collection)
            for child in node.get('operands') or ():
                visit(child, collection)

        for step in steps:
            if not isinstance(step, dict):
                continue
            if (fink_possible and step.get('op') == 'get_classification' and isinstance(step.get('classifier'), str) and step['classifier'].lower() in model_producers
                and any(isinstance(source, dict) and source.get('broker') in (None, 'fink') for source in step.get('sources') or ({},))):
                raise ValueError('Fink model producer retrieval requires version 26; recompile from its DSL text')
            if step.get('op') == 'confirm' and any(
                isinstance(source, dict) and source.get('broker') in (None, 'fink') and source.get('producer') in model_producers
                for source in step.get('sources') or ()
            ):
                raise ValueError('Fink model producer voices require version 26; recompile from its DSL text')
            visit(step.get('predicate'))
            for ref in step.get('required_components') or ():
                visit(ref)
            for operand in (step.get('field'), step.get('comparison_target'), *(step.get('group_by') or ())):
                if not isinstance(operand, str):
                    continue
                head, dot, path = operand.strip().partition('.')
                noun, at, qualifier = head.partition('@')
                if dot and noun in {'classification', 'crossmatch'}:
                    producer, colon, channel = qualifier.partition(':')
                    visit({'semantic_type': noun, 'field_path': path,
                           'producer': producer if at else None, 'channel': channel if colon else None})
        return value

    @model_validator(mode="before")
    @classmethod
    def taxonomy_union_meaning_contract(cls, value: Any) -> Any:
        """Old code-0 intent meant Meta only; never reinterpret it on load."""
        if not isinstance(value, dict) or type(value.get("dsl_version", 1)) is not int or value.get("dsl_version", 1) >= 25:
            return value

        def visit(node):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict):
                return
            if node.get("kind") == "comparison":
                for ref, literal in ((node.get("left"), node.get("right")),
                                     (node.get("right"), node.get("left"))):
                    if isinstance(ref, dict) and isinstance(literal, dict):
                        codes = literal.get("value")
                        if (ref.get("kind") == "reference" and ref.get("semantic_type") == "classification"
                            and ref.get("field_path") == "best.taxon" and literal.get("kind") == "literal"
                            and isinstance(codes, (list, tuple)) and any(type(code) is int and code == 0 for code in codes)):
                            raise ValueError("taxonomy code 0 changed to the all-root union in version 25; recompile from its DSL text")
            for key, item in node.items():
                if key != "value":
                    if isinstance(item, (list, tuple)):
                        for child in item:
                            visit(child)
                    else:
                        visit(item)

        for step in value.get("steps") or ():
            visit(step)
        return value

    @model_validator(mode="before")
    @classmethod
    def quantity_path_meaning_contract(cls, value: Any) -> Any:
        # Inspect serialized references before collection/component validation:
        # otherwise an obsolete element path would fail without the remedy.
        # Only semantic slots are inspected, never literals or provider params.
        from alertissimo.data_layer.semantic_model.semantic_paths import (
            _output_rename, reject_renamed_output_path, renamed_quantity_path, quantity_namespace_version, retired_quantity_path,
        )

        if not isinstance(value, dict):
            return value
        steps = value.get("steps")
        if not isinstance(steps, (list, tuple)):
            return value
        version = value.get("dsl_version", 1)
        old = type(version) is int and version < 16
        steps = [step.model_dump() if isinstance(step, BaseModel) else step for step in steps]
        sources = [source for step in steps if isinstance(step, dict) for source in step.get("sources") or ()]
        fink_possible = not sources or any(not isinstance(source, dict) or source.get("broker") in (None, "fink")
                                           for source in sources)
        fink_lsst_possible = any(
            isinstance(source, dict) and source.get("broker") in (None, "fink")
            and source.get("origin") in (None, "lsst")
            and (source.get("broker") == "fink" or source.get("origin") == "lsst")
            for source in sources
        )
        lasair_lsst_possible = not sources or any(
            not isinstance(source, dict) or (
                source.get("broker") in (None, "lasair") and source.get("origin") in (None, "lsst")
            ) for source in sources
        )
        origins = {source["origin"] for source in sources
                   if isinstance(source, dict) and source.get("origin")}
        rubin_possible = not origins or "lsst" in origins

        antares_sources = [
            source for source in sources if not isinstance(source, dict) or source.get("broker") in (None, "antares")
        ]
        antares_possible = not sources or bool(antares_sources)
        antares_lsst_possible = not sources or any(
            not isinstance(source, dict) or source.get("origin") in (None, "lsst")
            for source in antares_sources
        )

        def check(path, *, membership=False):
            if type(version) is int and version < FINK_RUBIN_PHOTOZ_VERSION:
                rename = _output_rename(path, version)
                if rename is not None and rename[1] in {ALERCE_CATSHTM_CATALOGUE_VERSION, FINK_RUBIN_PHOTOZ_VERSION}:
                    reject_renamed_output_path(path, workflow_version=version)
            if retired_quantity_path(path):
                raise ValueError(
                    f"quantity path {path!r} was retired in version 24; recompile from its DSL text"
                )
            required = quantity_namespace_version(
                path, fink_possible=fink_possible, lasair_lsst_possible=lasair_lsst_possible,
                classification_membership=membership, summary_membership=membership,
                antares_possible=antares_possible, antares_lsst_possible=antares_lsst_possible,
                rubin_possible=rubin_possible, fink_lsst_possible=fink_lsst_possible,
            )
            if type(version) is int and version < required:
                raise ValueError(
                    f"quantity namespace {path!r} changed in version {required}; recompile from its DSL text"
                )
            # Appending the old wrapper detects only quantities whose existing
            # container-presence semantics became scalar-presence semantics.
            if renamed_quantity_path(path) or (old and renamed_quantity_path(path + ".value")):
                raise ValueError(
                    f"quantity path {path!r} changed in version 16; recompile from its DSL text"
                )
            if type(version) is int and version < 22:
                from .predicates import _collection_paths
                for prefix, parameter in _collection_paths().parameter_scopes(path):
                    component = prefix.rsplit(".", 1)[-1]
                    if (not component.startswith("{") and
                        (parameter in ("band", "output") or component == component.lower()
                         and any(character.isalpha() for character in component))):
                        raise ValueError(
                            f"parameter component {component!r} uses the spelling contract changed in version 22; "
                            "recompile from its DSL text"
                        )

        def reference_path(ref):
            noun, path = ref.get("semantic_type"), ref.get("field_path", "")
            if not isinstance(noun, str) or not isinstance(path, str):
                return None
            producer, channel = ref.get("producer"), ref.get("channel")
            if isinstance(producer, str) or isinstance(channel, str):
                noun += "@" + (producer if isinstance(producer, str) else "*")
                if isinstance(channel, str):
                    noun += ":" + channel
            path = path.strip().strip(".")
            return noun + ("." + path if path else "")

        def reference(ref, collection=None, *, membership=False):
            if isinstance(ref, BaseModel):
                ref = ref.model_dump()
            if not isinstance(ref, dict):
                return
            if ref.get("kind") == "element_reference":
                path = ref.get("field_path")
                if collection and isinstance(path, str):
                    check(collection + "." + path)
            else:
                path = reference_path(ref)
                if path is not None:
                    check(path, membership=membership)

        def predicate(node, collection=None):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict) or node.get("kind") == "literal":
                return
            if (node.get("kind") == "quantifier" and type(version) is int
                and node.get("parameter") in (("positive", "reference"), ["positive", "reference"])):
                if node.get("quantifier") == "every" and version < CONTEST_EVERY_VERSION:
                    raise ValueError(f"for every over contests requires DSL version {CONTEST_EVERY_VERSION}; recompile from its DSL text")
                if version < CONTEST_QUANTIFIER_VERSION:
                    raise ValueError(f"contest quantifiers require DSL version {CONTEST_QUANTIFIER_VERSION}; recompile from its DSL text")
            if version == 1 and node.get("kind") in ("aggregate", "quantifier"):
                raise ValueError("collection predicates require dsl_version 2")
            if node.get("kind") == "aggregate":
                ref = node.get("reference", {})
                reference(ref, membership=node.get("function") == "count" and node.get("condition") is None)
                collection = reference_path(ref) if isinstance(ref, dict) else None
                predicate(node.get("condition"), collection)
                return
            if node.get("kind") == "exists":
                reference(node.get("reference"), collection, membership=True)
                return
            reference(node, collection)
            for name in ("reference", "left", "right", "operand"):
                predicate(node.get(name), collection)
            operands = node.get("operands", ())
            if isinstance(operands, (list, tuple)):
                for operand in operands:
                    predicate(operand, collection)

        for step in steps:
            if not isinstance(step, dict):
                continue
            if step.get("op") == "get_crossmatch" and isinstance(step.get("catalog"), str):
                catalog = step["catalog"].lower()
                check(f"crossmatch@{catalog}")
                for source in step.get("sources") or ():
                    broker = source.get("broker") if isinstance(source, dict) else getattr(source, "broker", None)
                    if broker:
                        check(f"crossmatch@{catalog}:{broker}")
            if step.get("op") == "get_classification" and step.get("classifier") == "r0b_lvra":
                check("classification@r0b_lvra:lasair")
            predicate(step.get("predicate"))
            for component in step.get("required_components") or ():
                reference(component)
            # These retained IR operations name full or record-relative operands
            # as strings (the color-magnitude operand is point-relative).
            for path in (step.get("field"), step.get("comparison_target"), step.get("magnitude_field"),
                         *(step.get("group_by") or ())):
                if isinstance(path, str):
                    path = path.strip().strip(".")
                    check(path)
                    from .predicates import _collection_paths
                    for noun in _collection_paths().concrete_record_types:
                        check(noun + "." + path)
        return value

    @model_validator(mode="before")
    @classmethod
    def gaia_source_meaning_contract(cls, value: Any) -> Any:
        """Refuse affected historical intent, without migrating completed receipts."""
        if not isinstance(value, dict) or type(value.get("dsl_version", 1)) is not int:
            return value
        version = value.get("dsl_version", 1)
        steps = value.get("steps", ())
        if not isinstance(steps, (list, tuple)):
            return value
        steps = [step.model_dump() if isinstance(step, BaseModel) else step for step in steps]
        sources = []
        for step in steps:
            authored = step.get("sources") if isinstance(step, dict) else None
            if isinstance(authored, (list, tuple)):
                sources.extend(source.model_dump() if isinstance(source, BaseModel) else source for source in authored)
        antares_possible = not sources or any(not isinstance(source, dict) or source.get("broker") in (None, "antares") for source in sources)
        antares_ztf_possible = not sources or any(
            not isinstance(source, dict)
            or source.get("broker") in (None, "antares") and source.get("origin") in (None, "ztf")
            for source in sources
        )

        def refuse():
            raise ValueError("this workflow's Gaia source or catalogue filter-domain meaning changed in version 17; recompile from its DSL text")

        def visit(node, collection=None, filtering=False):
            if isinstance(node, BaseModel):
                node = node.model_dump()
            if not isinstance(node, dict) or node.get("kind") == "literal":
                return
            if node.get("kind") == "quantifier" and node.get("parameter") in ("band", "filter"):
                filtering = True
            ref = node
            if (node.get("kind") == "element_reference" and isinstance(collection, dict)
                and isinstance(collection.get("field_path", ""), str) and isinstance(node.get("field_path", ""), str)):
                ref = {**collection, "field_path": collection.get("field_path", "") + "." + node.get("field_path", "")}
            if ref.get("semantic_type") == "crossmatch" and isinstance(ref.get("field_path"), str):
                path = ref["field_path"].strip().strip(".").replace("{filter}", "{band}")
                if version < 17 and filtering and "{band}" in path:
                    refuse()
                if (version < 21 and antares_possible and ref.get("producer") in (None, "*", "gsc")
                    and ref.get("channel") in (None, "*", "antares")
                    and (path in ("identity", "identity.object_id") or path.startswith("identity.object_id."))):
                    raise ValueError("GSC source identity changed from internal gscID2 to public hstID in version 21; recompile from its DSL text")
                if (version < 20 and antares_ztf_possible and ref.get("producer") in (None, "twomass_psc")
                    and ref.get("channel") in (None, "antares")
                    and re.fullmatch(r"photometry\.(?:J|H|K|\{band\})\.mag\.error", path, flags=re.IGNORECASE)):
                    raise ValueError("2MASS PSC magnitude errors changed to combined total uncertainties in version 20; recompile from its DSL text")
                if antares_possible:
                    from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
                    head = "crossmatch"
                    producer, channel = ref.get("producer"), ref.get("channel")
                    if producer is not None or channel is not None:
                        head += "@" + (producer or "*") + (":" + channel if channel is not None else "")
                    reject_renamed_output_path(head + "." + path, workflow_version=version)
                    if producer is None and channel in (None, "antares") and path.startswith("photometry.W"):
                        reject_renamed_output_path("crossmatch@allwise:antares." + path, workflow_version=version)
                if version < 17 and antares_possible and ref.get("producer") in (None, "gaia_dr3") and ref.get("channel") in (None, "antares"):
                    flux = any(path in (f"photometry.{band}.flux", f"photometry.{band}.flux.error")
                               for band in ("G", "BP", "RP", "{band}"))
                    if flux or path in ("position.ra.error", "position.dec.error"):
                        refuse()
            if node.get("kind") == "aggregate":
                visit(node.get("reference"), filtering=filtering)
                visit(node.get("condition"), node.get("reference"), filtering)
                return
            for name in ("reference", "left", "right", "operand"):
                visit(node.get(name), collection, filtering)
            operands = node.get("operands")
            if isinstance(operands, (list, tuple)):
                for operand in operands:
                    visit(operand, collection, filtering)

        for step in steps:
            if isinstance(step, dict):
                visit(step.get("predicate"))
                for component in step.get("required_components") or ():
                    visit(component)
                for operand in (step.get("field"), step.get("comparison_target"), *(step.get("group_by") or ())):
                    if isinstance(operand, str):
                        head, dot, path = operand.strip().partition(".")
                        noun, at, qualifier = head.partition("@")
                        if dot and noun == "crossmatch":
                            producer, colon, channel = qualifier.partition(":")
                            visit({"semantic_type": noun, "field_path": path,
                                   "producer": producer if at else None,
                                   "channel": channel if colon else None})
        return value


__all__ = [
    "ActionStep", "AggregateStep", "AnalyzeStep", "ClassifyStep", "ColorColorStep",
    "ColorMagnitudeStep", "CompareStep", "ConeSearchStep", "ConfirmStep",
    "DeriveStep", "ExportStep", "FilterStep", "FollowupRequestStep",
    "GetClassificationStep", "GetCrossmatchStep", "GetCutoutStep",
    "GetDataProductStep", "GetForcedPhotometryStep", "GetLightcurveStep", "GetMeasurementStep", "GetSummaryStep",
    "GetSpectrumStep", "GetStep", "LightcurveStep", "LookupStep", "MatchStep",
    "MethodAnalysisStep", "MonitorStep", "NotifyStep", "ProviderSelection", "SearchSelection",
    "SearchStep", "SemanticSearchStep", "Source", "SqlQueryStep", "Step",
    "StepUnion", "TargetKind", "TargetSelector", "TimeContext",
    "UtilityScoreStep", "WorkflowIR",
]
