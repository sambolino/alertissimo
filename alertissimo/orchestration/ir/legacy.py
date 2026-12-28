"""Execution step shapes used by DSL versions through 45.

The current lowerer, planner and run receipts share these shapes. The v46 loader
converts stored intent separately so receipt step indices retain their meaning.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import Field, StrictInt, field_validator, model_serializer, model_validator

from .operations import (
    IRModel, NonEmptyStr, PositiveFloat, Source, TargetSelector,
    _require_non_negative_delta, validate_required_components,
)
from .predicates import Predicate, SemanticReference, require_legacy_predicate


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
            require_legacy_predicate(predicate)
            validate_collection_predicate(predicate, origins=tuple(
                dict.fromkeys(source.origin for source in self.sources if source.origin)))
        return self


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
        validate_required_components(getattr(self, "op", ""), self.required_components, self.sources)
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
