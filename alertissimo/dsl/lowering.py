"""Lower declarative DSL surface intent into WorkflowIR plus result-view intent.

This is a semantic compiler boundary, not a planner. It preserves the scientist's
intent without selecting endpoints, binding provider parameters, or executing
anything. Scientific operations become ``WorkflowIR``; non-scientific presentation
instructions such as ``order by`` become a sibling ``ResultViewSpec``.
"""

from __future__ import annotations


from datetime import date, datetime, time, timedelta, timezone
import re
from typing import Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from alertissimo.data_layer.runtime.capability_graph import CapabilityGraph
from alertissimo.data_layer.runtime.classification_headline import classification_derived_reference, headline_reference
from alertissimo.data_layer.semantic_model.semantic_paths import output_taxon_path, renamed_output_path
from alertissimo.orchestration.ir.predicates import (
    BooleanPredicate,
    Predicate,
    SemanticReference,
    and_predicates,
    cone_separation_reference,
    contains_collection_predicate,
    iter_semantic_references,
)
from alertissimo.orchestration.ir.operations import (
    Binding, Bound, Cone, Instant, Position, Quantity, Source, Subject, TargetSelector,
)
from alertissimo.orchestration.ir.predicates import (
    NativeQuery, SpatialRelation, TemporalRelation, canonical_predicate, conjuncts, measurement_interval, qualify_unscoped_references, predicate_children, temporal_relation,
)
from alertissimo.orchestration.ir.steps import (
    ClassifyStep, ConfirmStep, DeriveColorColorStep, DeriveColorMagnitudeStep, DeriveLightcurveStep, DeriveStep,
    EnrichStep, ExportStep, MatchStep, MonitorStep, NotifyStep, PruneStep, RecencyStep,
    RetrieveClassificationStep, RetrieveCrossmatchStep, RetrieveCutoutStep, RetrieveDataProductStep,
    RetrieveForcedPhotometryStep, RetrieveLightcurveStep, RetrieveMeasurementStep,
    RetrievePopulationStep, RetrieveSpectrumStep, RetrieveStep, RetrieveSummaryStep,
    is_cone, is_lookup, is_search, is_semantic_search,
)
from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD, WorkflowIR
from alertissimo.orchestration.results import ResultOrderSpec, ResultViewSpec

from .capability_validation import (
    SurfaceCapabilityCheck,
    validate_surface_fragment_capabilities,
    validate_surface_capabilities,
)
from .fragment import fragment_surface_context
from .predicate_lowering import (
    PredicateLoweringError, UnitLiteralError, ValueQuantifierDeferred, lower_expression_predicate,
)
from .surface import (
    ConfirmClause,
    Duration,
    ExportClause,
    FilterClause,
    InsideClause,
    LatestClause,
    LookupCandidateSet,
    MatchClause,
    MonitorClause,
    NotifyClause,
    OrderByClause,
    RankedByClause,
    RANKED_BY_BETA_MESSAGE,
    RequirementClause,
    SurfaceFragment,
    SurfaceScript,
    WhereClause,
    WithinClause,
)
from .validation import (
    resolve_order_reference,
    extract_semantic_record_references,
    resolve_record_type,
    validate_surface_semantics,
)


class SurfaceLoweringError(ValueError):
    """A valid surface construct cannot yet be represented faithfully downstream."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        clause_index: int | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.clause_index = clause_index
        location = f"clause {clause_index}: " if clause_index is not None else ""
        super().__init__(f"{location}{message} [{code}]")


class SurfaceCompilation(BaseModel):
    """Scientific workflow intent and orthogonal presentation intent."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workflow: WorkflowIR
    view: ResultViewSpec = ResultViewSpec()


class _SemanticPaths(Protocol):
    record_types: frozenset[str]

    def is_valid(self, semantic_path: str) -> bool: ...


_COLOR_MAGNITUDE_RE = re.compile(
    r"^color(?:[-_ ]?)magnitude\s+(?P<color>\S+)\s+vs\s+(?P<magnitude>\S+)$",
    re.IGNORECASE,
)
_COLOR_COLOR_RE = re.compile(
    r"^color(?:[-_ ]?)color\s+(?P<x>\S+)\s+vs\s+(?P<y>\S+)$",
    re.IGNORECASE,
)
_DURATION_SECONDS = {
    "s": 1.0,
    "min": 60.0,
    "h": 3600.0,
    "d": 86400.0,
    "w": 604800.0,
}
_ANGLE_TO_ARCSEC = {
    "arcsec": 1.0,
    "arcmin": 60.0,
    "deg": 3600.0,
}
_LOCAL_REQUIREMENTS = frozenset({"color_magnitude", "color_color"})


def _semantic_path_model() -> _SemanticPaths:
    from alertissimo.data_layer.semantic_model import SemanticPathModel

    return SemanticPathModel.from_ontology()


def _duration(value: Duration) -> timedelta:
    return timedelta(seconds=value.value * _DURATION_SECONDS[value.unit])


def _candidate_sources(
    surface: SurfaceScript,
    *,
    broker: str | None = None,
) -> list[Source]:
    brokers = (broker,) if broker is not None else surface.candidates.effective_brokers
    return [
        Source(origin=origin, broker=effective_broker)
        for origin in surface.candidates.origins
        for effective_broker in (brokers or (None,))
    ]


def _candidate_pair_surface(surface, source):
    """Transient proof context; authored confirmation voices stay on the full surface."""
    candidates = surface.candidates.model_copy(update={
        "origins": (source.origin,), "broker": source.broker, "brokers": (),
    })
    return surface.model_copy(update={"candidates": candidates})


def _counterpart_source(origin: str, broker: str | None) -> Source:
    return (
        Source(origin=origin, broker=broker)
        if broker is not None
        else Source(origin=origin)
    )


def _within_bounds(clause: WithinClause) -> tuple[Bound, Bound]:
    def bound(value, *, upper=False):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            instant = datetime.combine(date.fromisoformat(value), time.max if upper else time.min, timezone.utc)
        else:
            instant = datetime.fromisoformat(value)
        return Bound(anchor=Instant(kind="at", at=instant))

    return bound(clause.start), bound(clause.end, upper=True)


def _within(clause: WithinClause, *, clause_index: int) -> TemporalRelation:
    subject = Subject(grain="measurement", element=None if clause.mode == "detection" else clause.mode)
    try:
        if clause.duration is not None:
            from .predicate_lowering import directional_interval, time_anchor
            return directional_interval(subject, time_anchor(clause.relative_to),
                                        clause.direction, _duration(clause.duration))

        start, end = _within_bounds(clause)
    except (ValueError, OverflowError) as exc:
        raise SurfaceLoweringError(
            f"invalid within window: {exc}", code="invalid_time_window", clause_index=clause_index,
        ) from exc
    if start.anchor.at > end.anchor.at:
        raise SurfaceLoweringError(
            "the window starts after it ends", code="invalid_time_window", clause_index=clause_index,
        )
    return TemporalRelation(subject=subject, start=start, end=end)


def _radius_arcsec(clause: InsideClause, *, clause_index: int) -> float:
    unit = clause.radius.unit
    if unit is None:
        raise SurfaceLoweringError(
            "inside radius requires an explicit deg, arcmin, or arcsec unit for IR lowering",
            code="ambiguous_angle_unit",
            clause_index=clause_index,
        )
    return clause.radius.value * _ANGLE_TO_ARCSEC[unit]


def _first_filter_index(surface: SurfaceScript) -> int:
    return next(
        (
            index
            for index, clause in enumerate(surface.clauses)
            if isinstance(clause, FilterClause)
        ),
        len(surface.clauses),
    )


def _validate_candidate_clause_placement(surface: SurfaceScript) -> None:
    """Reject candidate constraints that the current IR would otherwise drop."""
    selection_seen = False
    for index, clause in enumerate(surface.clauses):
        if isinstance(clause, (InsideClause, WithinClause)) and isinstance(
            surface.candidates, LookupCandidateSet
        ):
            raise SurfaceLoweringError(
                f"{clause.kind} on an explicit lookup has no supported selection realization",
                code="unsupported_lookup_constraint", clause_index=index,
            )
        if selection_seen and isinstance(clause, (InsideClause, WithinClause, WhereClause)):
            raise SurfaceLoweringError(
                f"{clause.kind} belongs to the initial search and must precede later stages",
                code="late_candidate_constraint", clause_index=index,
            )
        if isinstance(clause, (LatestClause, FilterClause, ConfirmClause, MatchClause, RequirementClause)):
            selection_seen = True


def _semantic_predicate(
    expression: str,
    *,
    record_types: frozenset[str],
    clause_index: int,
    scoped_noun: str | None = None,
    scoped_producer: str | None = None,
    scoped_channel: str | None = None,
    before_latest: bool = False,
) -> Predicate:
    try:
        return lower_expression_predicate(
            expression,
            record_types,
            scoped_noun=scoped_noun,
            scoped_producer=scoped_producer,
            scoped_channel=scoped_channel,
            before_latest=before_latest,
        )
    except ValueQuantifierDeferred as exc:
        raise SurfaceLoweringError(str(exc), code="deferred_capability", clause_index=clause_index) from exc
    except PredicateLoweringError as exc:
        raise SurfaceLoweringError(
            str(exc),
            code="invalid_unit_literal" if isinstance(exc, UnitLiteralError) else "ungrounded_predicate",
            clause_index=clause_index,
        ) from exc


def _scoped_requirement_predicate(
    surface: SurfaceScript,
    clause: RequirementClause,
    *,
    noun: str,
    record_types: frozenset[str],
    clause_index: int,
    before_latest: bool = False,
    default_channel: bool = True,
) -> Predicate | None:
    if clause.brokers:
        alternatives = tuple(dict.fromkeys(
            predicate
            for requirement in clause.broker_requirements()
            for predicate in [_scoped_requirement_predicate(
                surface, requirement, noun=noun, record_types=record_types,
                clause_index=clause_index, before_latest=before_latest,
            )]
            if predicate is not None
        ))
        if not alternatives:
            return None
        return alternatives[0] if len(alternatives) == 1 else BooleanPredicate(
            operator="or", operands=alternatives,
        )
    predicates = [
        _semantic_predicate(
            expression,
            record_types=record_types,
            clause_index=clause_index,
            scoped_noun=noun,
            scoped_producer=clause.source,
            scoped_channel=clause.via or (surface.candidates.broker if default_channel or clause.source else None),
            before_latest=before_latest,
        )
        for expression in clause.predicates
    ]
    return and_predicates(predicates)


def _summary_feature_reference(ref):
    return ref.semantic_type == "summary" and "feature" in ref.field_path.split(".")


def _initial_evidence_predicate(surface, *, record_types, graph=None):
    """Initial conditions requiring shared evidence, proved separately per pair."""
    if surface.provider_selection is not None:
        return None
    sources = _candidate_sources(surface)
    if any(source.broker is None or source.origin is None for source in sources):
        return None
    initial = surface.clauses[:_first_filter_index(surface)]
    conditions = [_semantic_predicate(clause.condition, record_types=record_types, clause_index=index)
                  for index, clause in enumerate(initial) if isinstance(clause, WhereClause)]
    conditions.extend(_scoped_requirement_predicate(
        surface, clause, noun=resolve_record_type(clause.product, record_types),
        record_types=record_types, clause_index=index,
    ) for index, clause in enumerate(initial) if isinstance(clause, RequirementClause) and clause.predicates)
    predicate = and_predicates(conditions)
    if predicate is None:
        return None
    if graph is not None and _intrinsic_where_records(surface, predicate, graph, record_types):
        # The tagged population and its residual belong to discovery. A Get
        # against ordinary history cannot supply or replace the endpoint tag.
        return None
    if len(sources) > 1:
        return predicate if any(_initial_evidence_predicate(
            _candidate_pair_surface(surface, source), record_types=record_types, graph=graph,
        ) is not None for source in sources) else None
    # Component references still cannot invent a parent retrieval. Leave these
    # programs on their existing pure-lowering/admission path: lowering emits no
    # implicit parent, while capability validation reports the item-4a deferral.
    for reference in iter_semantic_references(predicate):
        if (reference.semantic_type == "lightcurve"
            and reference.field_path.split(".")[0] == "forced_photometry_points"
            and not any(
                resolve_record_type(requirement.product, record_types) == "lightcurve"
                and reference.channel in (None, requirement.via or surface.candidates.broker)
                for clause in initial if isinstance(clause, RequirementClause)
                for requirement in clause.broker_requirements()
            )):
            return None
    if any(isinstance(clause, MatchClause) for clause in initial):
        return None
    if any(isinstance(clause, ConfirmClause) for clause in initial):
        # Preserve already-admitted search/lookup confirmation behavior. Only a
        # search lacking its initial predicate material enters shared scheduling.
        from alertissimo.orchestration.ir.predicates import contains_collection_predicate
        from alertissimo.orchestration.validation import validate_step_capabilities
        try:
            candidate, _ = _candidate_operation(surface, record_types=record_types)
        except SurfaceLoweringError:
            return None  # Preserve the existing candidate-placement diagnostic.
        if (graph is None or not is_search(candidate)
            or contains_collection_predicate(predicate)
            or validate_step_capabilities(candidate, graph).status == "supported"):
            return None
    references = tuple(iter_semantic_references(predicate))
    cone_condition = any(isinstance(clause, InsideClause) for clause in initial) and any(
        cone_separation_reference(ref) for ref in references
    )
    classification_only = all(ref.semantic_type in {"summary", "classification"} for ref in references)
    if classification_only and not cone_condition and not (
        any(_summary_feature_reference(ref) for ref in references)
        and all(ref.semantic_type == "summary" for ref in references)
    ):
        try:
            candidate, _ = _candidate_operation(surface, record_types=record_types)
        except SurfaceLoweringError:
            return None  # Preserve the candidate's existing diagnostic.
        if _initial_material_predicate(surface, candidate, predicate=predicate, shared=True) is None:
            return None  # Keep the existing method/channel selection guards.
    if graph is not None:
        from alertissimo.orchestration.ir.predicates import contains_collection_predicate
        from alertissimo.orchestration.validation import initial_material_gaps
        # Preserve discovery's existing scalar residual boundary when every
        # requested field is already supplied there. Enrichment then receives
        # only survivors. Collections still need their explicit local stage;
        # headline derivability alone does not prove the policy's recipe material.
        if (not cone_condition and not contains_collection_predicate(predicate)
            and not any(classification_derived_reference(ref) for ref in references)):
            try:
                candidate, _ = _candidate_operation(surface, record_types=record_types)
            except SurfaceLoweringError:
                return predicate  # Canonical lowering retains the candidate diagnostic.
            if not initial_material_gaps(predicate, (candidate,), graph, discovery_only=True):
                return None
    return predicate


def _initial_evidence_candidate(step, predicate, graph):
    """Retain each pair's native superset using the shared population proof."""
    from alertissimo.orchestration.validation import initial_discovery_candidate, _InitialEvidencePopulationError
    if is_lookup(step):
        return step  # Explicit IDs already bound the population on every pair.
    narrowed = []
    for source in step.sources:
        try:
            narrowed.append(initial_discovery_candidate(
                step.model_copy(update={"sources": [source]}), predicate, graph,
            ))
        except _InitialEvidencePopulationError as error:
            raise SurfaceLoweringError(f"{source.broker}/{source.origin}: {error}",
                                       code="initial_evidence_population_unavailable") from error
    if len(narrowed) == 1:
        return narrowed[0]
    return _replace_condition(step, and_predicates(
        tuple(candidate.condition for candidate in narrowed if candidate.condition is not None)
    ))


def _append_initial_evidence(steps, predicate, graph, surface, record_types):
    """Explicit material wins; schedule missing evidence for every candidate pair."""
    preview = _require_referenced_components(WorkflowIR(steps=steps + [PruneStep(where=predicate)]), graph)
    steps[:] = list(preview.steps[:-1])
    sources = _candidate_sources(surface)
    automatic = []
    for source in sources:
        context = _candidate_pair_surface(surface, source) if len(sources) > 1 else surface
        try:
            automatic.extend(_append_pair_initial_evidence(
                steps, predicate, graph, context, record_types,
                pair=source if len(sources) > 1 else None,
            ))
        except SurfaceLoweringError as error:
            raise SurfaceLoweringError(f"{source.broker}/{source.origin}: {error}",
                                       code=error.code, clause_index=error.clause_index) from error
    target = len(steps)
    for index in automatic:
        steps[index] = steps[index].model_copy(update={"evidence_for": target})


def _append_pair_initial_evidence(steps, predicate, graph, surface, record_types, *, pair=None):
    """Prove one pair's material without borrowing another pair's assertions."""
    from alertissimo.orchestration.validation import initial_material_gaps
    def material_steps():
        if pair is None:
            return steps
        channels = {pair.broker} | {ref.channel for ref in iter_semantic_references(predicate)
                                   if ref.channel is not None}
        material = []
        for earlier in steps:
            # A discovery stream alone does not cover the union population.
            if not isinstance(earlier, EnrichStep):
                continue
            sources = [source for source in earlier.sources
                       if source.origin in (None, pair.origin) and source.broker in channels]
            if sources:
                material.append(earlier.model_copy(update={"sources": sources}))
        return material
    def material_gaps():
        absent = set(initial_material_gaps(predicate, material_steps(), graph))
        if pair is not None:
            summaries = {ref.qualified_record_type + ("." + ref.field_path if ref.field_path else "")
                         for ref in iter_semantic_references(predicate) if ref.semantic_type == "summary"}
            discovery = [step.model_copy(update={"sources": [pair]}) for step in steps
                         if isinstance(step, RetrievePopulationStep)]
            absent.difference_update(summaries - set(initial_material_gaps(predicate, discovery, graph)))
            cone_fields = {ref.qualified_record_type + "." + ref.field_path for ref in iter_semantic_references(predicate)
                           if cone_separation_reference(ref)}
            cones = [step for step in steps if is_cone(step)]
            # A broker-qualified cone distance can be unknown on objects discovered
            # only by another broker. Evaluate that absence in the local condition.
            if cone_fields and cones:
                absent.difference_update(cone_fields - set(initial_material_gaps(predicate, cones, graph)))
        return tuple(sorted(absent))
    missing = set(material_gaps())
    references = tuple(iter_semantic_references(predicate))
    # A classification mapping on discovery establishes derivability,
    # not the complete material needed for the reviewed headline policy. Retain
    # its classification request unless an existing Get already supplies it;
    # the planner owns physical reuse of equivalent discovery acquisitions.
    headline_labels = {
        ref.qualified_record_type + "." + ref.field_path
        for ref in references if classification_derived_reference(ref)
    }
    retrieved_headlines = set()
    if headline_labels:
        for earlier in material_steps():
            if isinstance(earlier, EnrichStep):
                retrieved_headlines.update(headline_labels - set(initial_material_gaps(predicate, (earlier,), graph)))
    groups = {}
    for ref in references:
        label = ref.qualified_record_type + ("." + ref.field_path if ref.field_path else "")
        needs_headline = label in headline_labels - retrieved_headlines
        if label not in missing and not needs_headline:
            continue
        if ref.semantic_type == "summary" and not _summary_feature_reference(ref):
            continue
        channel = ref.channel or surface.candidates.broker
        producer = ref.producer
        if ref.semantic_type in {"summary", "measurement", "lightcurve"} and producer in surface.candidates.origins:
            producer = None
        if ref.semantic_type == "classification":
            producer = None  # Retain alternatives needed by the whole condition.
        groups.setdefault((ref.semantic_type, producer, channel), []).append(ref)
    automatic = []
    for (noun, producer, channel), refs in groups.items():
        if noun == "lightcurve" and any(ref.field_path.startswith("forced_photometry_points") for ref in refs):
            raise SurfaceLoweringError("item 4a: forced components require an explicit parent retrieval",
                                       code="initial_evidence_component_parent")
        requirement = RequirementClause(product=noun, source=producer, via=channel)
        retrieval = _lower_requirement(surface, requirement, clause_index=0, record_types=record_types)
        if not isinstance(retrieval, EnrichStep):
            raise SurfaceLoweringError("initial evidence needs an existing Get recipe", code="initial_evidence_unavailable")
        # Exact requested leaves prevent reuse of a partial discovery projection
        # merely because it emitted another field in the same top-level branch.
        components = tuple(dict.fromkeys(ref for ref in refs if ref.field_path and not classification_derived_reference(ref)))
        retrieval = type(retrieval).model_validate({**retrieval.model_dump(), "required_components": components})
        automatic.append(len(steps))
        steps.append(retrieval)
    missing = material_gaps()
    if missing:
        raise SurfaceLoweringError("initial evidence has no guaranteed recipe material: " + repr(missing),
                                   code="initial_evidence_unavailable")
    return automatic


def _initial_material_predicate(
    surface: SurfaceScript, step, *, predicate: Predicate | None = None, shared: bool = False,
) -> Predicate | None:
    """Identify classification material without losing method/channel guards.

    This is semantic scheduling only. It does not choose endpoints or broaden a
    predicate-defined search stream. Retrieval capability checks prove field
    mappings separately. Temporal membership remains on discovery and uses its
    existing capability proof before any targeted retrieval. Summary conditions
    travel with the whole predicate; no Boolean branch is pruned on its own.
    Shared scheduling also admits lookup and native-narrowed populations; its
    candidate validation owns their population proof. Pure legacy lowering keeps
    the existing cone/time boundary and native-only discovery behavior.
    """
    predicate = predicate if predicate is not None else step.condition
    if not isinstance(step, RetrievePopulationStep) or predicate is None:
        return None
    if not shared and not is_cone(step) and not (
        is_semantic_search(step)
        and step.interval is not None
        and len(step.sources) == 1
    ):
        # Without a cone, require a temporal population and its existing proof.
        # Never turn an external condition or latest into an archive-wide scan.
        return None
    if not step.sources or any(source.broker is None for source in step.sources):
        return None
    initial = surface.clauses[:_first_filter_index(surface)]
    if any(isinstance(clause, MatchClause) or not shared and isinstance(clause, ConfirmClause) for clause in initial):
        return None
    references = tuple(iter_semantic_references(predicate))
    if any(ref.semantic_type not in {"summary", "classification"} for ref in references):
        return None
    classifications = tuple(ref for ref in references if ref.semantic_type == "classification")
    normalized = any(classification_derived_reference(ref) for ref in classifications)
    channels = {ref.channel or (surface.candidates.broker if normalized or shared and ref.producer is None else None)
                for ref in classifications}
    if not channels or None in channels:
        return None
    if not shared and not normalized and channels <= {source.broker for source in step.sources}:
        return None  # Preserve existing native-only discovery realization.
    if len(channels) > 1 and len(step.sources) != 1:
        return None
    summaries = tuple(ref for ref in references if ref.semantic_type == "summary")
    if summaries and (len(step.sources) != 1 or any(
        ref.channel is not None and ref.channel not in channels | {step.sources[0].broker}
        for ref in summaries
    )):
        return None
    generic_material = set()
    for clause in initial:
        if not isinstance(clause, RequirementClause):
            continue
        if resolve_record_type(clause.product, frozenset({"classification"})) != "classification":
            continue
        for requirement in clause.broker_requirements():
            channel = requirement.via or surface.candidates.broker
            if channel not in channels:
                continue
            if requirement.source is None:
                generic_material.add(channel)
                continue
            if any(headline_reference(ref) for ref in classifications if ref.channel in (None, channel)):
                # A narrowed classifier view cannot establish default precedence.
                return None
            if any(ref.producer is None or ref.producer.lower() != requirement.source.lower()
                   for ref in classifications if ref.channel == channel):
                # Local model selection must not remove another model needed by
                # the original condition before it can be evaluated.
                return None
    if any(len({ref.producer for ref in classifications if ref.channel == channel}) > 1
           and channel not in generic_material for channel in channels):
        # Several implicit model-specific Gets would successively select away
        # other needed models. Require a generic material request for this case.
        return None
    return predicate


def _confirmation_scope(
    surface: SurfaceScript, *, record_types: frozenset[str],
) -> tuple[dict[int, Predicate | None], frozenset[int]]:
    return {
        index: (_semantic_predicate(clause.condition, record_types=record_types, clause_index=index)
                if clause.condition else None)
        for index, clause in enumerate(surface.clauses) if isinstance(clause, ConfirmClause)
    }, frozenset()


def _native_queries(selection, sources, *, clause_index: int) -> tuple[NativeQuery, ...]:
    from alertissimo.orchestration.validation import provider_selection_issue

    matches = tuple(source for source in sources if selection.broker in (None, source.broker))
    if issue := provider_selection_issue(selection.kind, matches):
        raise SurfaceLoweringError(issue, code="unsupported_provider_selection", clause_index=clause_index)
    form = "query" if selection.kind == "native" else "topic"
    return tuple(NativeQuery(form=form, text=selection.text, source=source) for source in matches)


def _candidate_operation(
    surface: SurfaceScript, *, record_types: frozenset[str],
) -> tuple[RetrievePopulationStep, frozenset[int]]:
    """Lower the clause into one population with a single condition tree."""
    _validate_candidate_clause_placement(surface)
    sources = _candidate_sources(surface)
    candidate = surface.candidates
    target = TargetSelector(ids=list(candidate.ids), kind=candidate.target_kind) if isinstance(candidate, LookupCandidateSet) else None
    latest = [index for index, clause in enumerate(surface.clauses) if isinstance(clause, LatestClause)]
    if len(latest) > 1:
        raise SurfaceLoweringError("only one latest selector is currently supported",
                                   code="multiple_latest_constraints", clause_index=latest[1])
    predicates = []
    consumed = set()
    seen = set()
    for index, clause in enumerate(surface.clauses):
        if isinstance(clause, (InsideClause, WithinClause)):
            keyword = "inside" if isinstance(clause, InsideClause) else "time"
            if keyword in seen:
                raise SurfaceLoweringError(f"only one top-level {keyword} constraint is currently supported",
                                           code=f"multiple_{keyword}_constraints", clause_index=index)
            seen.add(keyword)
            if isinstance(clause, InsideClause):
                predicates.append(SpatialRelation(
                    subject=Subject(grain="object"),
                    region=Cone(center=Position(ra=clause.ra, dec=clause.dec),
                                radius=Quantity(value=_radius_arcsec(clause, clause_index=index), unit="arcsec")),
                ))
            else:
                predicates.append(measurement_interval(_within(clause, clause_index=index)))
        elif isinstance(clause, WhereClause):
            predicates.append(_semantic_predicate(clause.condition, record_types=record_types, clause_index=index))
        else:
            continue
        consumed.add(index)
    if surface.provider_selection is not None:
        selected = _native_queries(surface.provider_selection, sources, clause_index=0)
        if target is None and not seen:
            sources = [query.source for query in selected]
        predicates.extend(selected)
    entity = "event" if candidate.kind == "events" or target is not None and target.kind == "event" else None
    return RetrievePopulationStep(sources=sources, target=target, entity=entity,
                                  where=and_predicates(predicates)), frozenset(consumed)


def _replace_condition(step: RetrievePopulationStep, predicate: Predicate | None, *, keep_native: bool = True):
    routing = tuple(node for node in conjuncts(step.where)
                    if isinstance(node, SpatialRelation) or temporal_relation(node) is not None
                    or keep_native and isinstance(node, NativeQuery))
    return step.model_copy(update={"where": and_predicates((*routing, predicate))})


def _normalized_product(product: str) -> str:
    return re.sub(r"[-\s]+", "_", product.strip().lower())


def _require_plain_product(
    clause: RequirementClause,
    noun: str,
    *,
    clause_index: int,
) -> None:
    if _normalized_product(clause.product) != noun:
        raise SurfaceLoweringError(
            f"details in {clause.product!r} need a product-specific lowering rule",
            code="unsupported_product_detail",
            clause_index=clause_index,
        )


def _reject_method(clause: RequirementClause, *, clause_index: int) -> None:
    if clause.method is not None:
        raise SurfaceLoweringError(
            "this requirement cannot yet preserve an explicit producing method in its IR operation",
            code="unsupported_requirement_method",
            clause_index=clause_index,
        )


def _reject_producer(clause: RequirementClause, *, clause_index: int) -> None:
    if clause.source is not None:
        raise SurfaceLoweringError(
            "this IR retrieval operation cannot yet preserve the requested semantic producer",
            code="unrepresentable_producer_constraint",
            clause_index=clause_index,
        )


def _lower_requirement(
    surface: SurfaceScript,
    clause: RequirementClause,
    *,
    clause_index: int,
    record_types: frozenset[str],
):
    noun = resolve_record_type(clause.product, record_types)
    if noun is None:
        raise SurfaceLoweringError(
            "requirement must resolve to one ontology record type before lowering",
            code="unresolved_requirement",
            clause_index=clause_index,
        )

    product = _normalized_product(clause.product)
    if noun == "summary" and "." in clause.product:
        # Component identifiers retain the ontology's colour-pair spelling and
        # the extractor's case independently of the folded product noun.
        product = noun + "." + clause.product.partition(".")[2]
    if product.startswith(noun + "."):
        plain = clause.model_copy(update={"product": noun})
        step = _lower_requirement(surface, plain, clause_index=clause_index, record_types=record_types)
        if not isinstance(step, EnrichStep):
            raise SurfaceLoweringError("components require a retrieval product",
                                       code="unsupported_product_detail", clause_index=clause_index)
        return type(step).model_validate({**step.model_dump(), "required_components": (
            SemanticReference(semantic_type=noun, field_path=product[len(noun) + 1:],
                              producer=clause.source, channel=clause.via or surface.candidates.broker),
        )})

    if clause.kind == "derive":
        return _lower_derivation(clause, noun, clause_index)
    if clause.method is not None or noun in _LOCAL_REQUIREMENTS:
        raise SurfaceLoweringError("use derive for local computation", code="derive_required", clause_index=clause_index)

    effective_broker = clause.via or surface.candidates.broker
    sources = _candidate_sources(surface, broker=effective_broker)

    if noun == "crossmatch":
        if clause.source:
            if replacement := renamed_output_path(f"crossmatch@{clause.source.lower()}"):
                raise SurfaceLoweringError(
                    f"crossmatch producer {clause.source!r} was renamed to {replacement.partition('@')[2]!r}",
                    code="renamed_output", clause_index=clause_index,
                )
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        return RetrieveCrossmatchStep(sources=sources, catalog=clause.source)

    if noun == "classification":
        _require_plain_product(clause, noun, clause_index=clause_index)
        return RetrieveClassificationStep(
            sources=sources,
            classifier=clause.source,
        )

    if noun == "summary":
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        _reject_producer(clause, clause_index=clause_index)
        return RetrieveSummaryStep(sources=sources)

    if noun == "measurement":
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        _reject_producer(clause, clause_index=clause_index)
        return RetrieveMeasurementStep(sources=sources)

    if noun == "lightcurve":
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        _reject_producer(clause, clause_index=clause_index)
        return RetrieveLightcurveStep(sources=sources)

    if noun == "forced_photometry":
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        _reject_producer(clause, clause_index=clause_index)
        return RetrieveForcedPhotometryStep(sources=sources)

    if noun == "cutout":
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        _reject_producer(clause, clause_index=clause_index)
        return RetrieveCutoutStep(sources=sources)

    if noun == "spectrum":
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        _reject_producer(clause, clause_index=clause_index)
        return RetrieveSpectrumStep(sources=sources)

    if noun == "data_product":
        _require_plain_product(clause, noun, clause_index=clause_index)
        _reject_method(clause, clause_index=clause_index)
        _reject_producer(clause, clause_index=clause_index)
        return RetrieveDataProductStep(sources=sources)

    raise SurfaceLoweringError(
        f"ontology product {noun!r} has no canonical retrieval/derivation IR mapping yet",
        code="unmapped_requirement_type",
        clause_index=clause_index,
    )


def _lower_derivation(clause, noun, clause_index):
    window = _within(clause.window, clause_index=clause_index) if clause.window else None
    if noun == "lightcurve" and clause.product.casefold() == "lightcurve":
        method = clause.method or LIGHTCURVE_DERIVATION_METHOD
        if method not in {"composite", LIGHTCURVE_DERIVATION_METHOD}:
            raise SurfaceLoweringError(
                "unknown lightcurve method; use composite or photometry_v1",
                code="unknown_derivation_method", clause_index=clause_index,
            )
        return DeriveLightcurveStep(method=method, window=window)
    if noun == "classification" and clause.method and clause.product.casefold() == "classification":
        raise SurfaceLoweringError(
            f"no local classifier named {clause.method} is registered",
            code="unknown_local_classifier", clause_index=clause_index,
        )
    if noun == "color_magnitude" and clause.method is None and (match := _COLOR_MAGNITUDE_RE.fullmatch(clause.product)):
        return DeriveColorMagnitudeStep(method="nearest_v1", window=window,
                                        color=match["color"], magnitude_field=match["magnitude"])
    if noun == "color_color" and clause.method is None and (match := _COLOR_COLOR_RE.fullmatch(clause.product)):
        return DeriveColorColorStep(method="nearest_v1", window=window, color_x=match["x"], color_y=match["y"])
    raise SurfaceLoweringError(
        "expected derive lightcurve, derive color-magnitude <colour> vs <field>, "
        "derive color-color <colour> vs <colour>, or derive classification using <method>",
        code="invalid_derivation", clause_index=clause_index,
    )


def _append_derived_step(steps, step, surface, graph):
    """Record needed light curves as ordinary evidence Gets before derivation."""
    from alertissimo.orchestration.validation import validate_step_capabilities

    start = max(index for index, item in enumerate(steps) if isinstance(item, RetrievePopulationStep))
    if any(isinstance(item, RetrieveLightcurveStep) for item in steps[start:]):
        steps.append(step)
        return
    sources = [
        source for source in _candidate_sources(surface)
        if validate_step_capabilities(RetrieveLightcurveStep(sources=[source]), graph).status == "supported"
    ]
    if not sources:
        raise SurfaceLoweringError("no lightcurve retrieval is available for derive", code="derivation_evidence_unavailable")
    steps.extend((RetrieveLightcurveStep(sources=sources, evidence_for=len(steps) + 1), step))


def _lower_requirements(
    surface: SurfaceScript,
    clause: RequirementClause,
    *,
    clause_index: int,
    record_types: frozenset[str],
    semantic_paths=None,
    graph: CapabilityGraph | None = None,
):
    """Expand an abstract ontology family to supported existing retrievals.

    Family membership supplies the vocabulary; canonical Get operations and
    provider capability admission supply availability. No enum aliases or local
    derivations are invented, and no new executable IR operation is required.
    """
    model = semantic_paths or _semantic_path_model()
    noun = resolve_record_type(clause.product, record_types)
    if noun not in getattr(model, "abstract_record_types", ()):
        return (_lower_requirement(
            surface, clause, clause_index=clause_index, record_types=record_types,
        ),)
    _require_plain_product(clause, noun, clause_index=clause_index)
    if clause.source is not None or clause.method is not None or clause.predicates:
        raise SurfaceLoweringError(
            "family retrieval requires concrete requirements for producer, method or predicate constraints",
            code="constrained_family_requirement", clause_index=clause_index,
        )
    brokers = (clause.via,) if clause.via is not None else surface.candidates.effective_brokers
    if not brokers:
        raise SurfaceLoweringError(
            "family retrieval requires a broker through via or the candidate clause",
            code="family_broker_required", clause_index=clause_index,
        )
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    from alertissimo.orchestration.validation import validate_step_capabilities

    capability_graph = graph if graph is not None else build_capability_graph()
    steps = []
    for child in model.descendants(noun):
        requirement = clause.model_copy(update={"product": child})
        try:
            step = _lower_requirement(
                surface, requirement, clause_index=clause_index, record_types=record_types,
            )
        except SurfaceLoweringError:
            # A recognized concept without a provider Get realization is not an
            # available broker enrichment (e.g. a local color-color derivation).
            continue
        if not isinstance(step, EnrichStep):
            continue
        supported = [
            item.source for item in validate_step_capabilities(step, capability_graph).source_results
            if item.status == "supported" and item.source is not None
        ]
        if supported:
            steps.append(step.model_copy(update={"sources": supported}))
    if not steps:
        raise SurfaceLoweringError(
            f"broker {brokers[0] if len(brokers) == 1 else brokers!r} has no supported retrievals in ontology family {noun!r} for the candidate origins",
            code="unsupported_family_requirement", clause_index=clause_index,
        )
    return tuple(steps)


def _append_match(steps, surface: SurfaceScript, clause: MatchClause, *, clause_index: int, protected_prefix=0) -> None:
    from alertissimo.orchestration.matching.match import position_match_radius

    if clause.via is not None and clause.counterpart_origin is None:
        raise SurfaceLoweringError("match via <broker> requires an external 'from <origin>' counterpart",
                                   code="match_via_without_counterpart", clause_index=clause_index)
    if clause.within is not None:
        raise SurfaceLoweringError("temporal Match execution is deferred until object-level time anchors are defined",
                                   code="invalid_match", clause_index=clause_index)
    radius = position_match_radius(clause.on)
    if radius is None:
        raise SurfaceLoweringError("match requires 'position inside <angle>'",
                                   code="invalid_match", clause_index=clause_index)
    owner = next(index for index in range(len(steps) - 1, -1, -1)
                 if isinstance(steps[index], (RetrievePopulationStep, MatchStep)))
    set_index = sum(isinstance(step, (RetrievePopulationStep, MatchStep)) for step in steps[:owner])
    working = steps[owner].name or f"set_{set_index if owner >= protected_prefix else owner}"
    if owner >= protected_prefix:
        steps[owner] = steps[owner].model_copy(update={"name": working})
    counterpart = working
    if clause.counterpart_origin is not None:
        counterpart = f"counterparts_{sum(isinstance(step, MatchStep) for step in steps)}"
        steps.append(RetrievePopulationStep(name=counterpart, sources=[
            _counterpart_source(clause.counterpart_origin, clause.via or surface.candidates.broker),
        ]))
    steps.append(MatchStep(
        bindings=[Binding(set=working, grain="object", alias="candidate"),
                  Binding(set=counterpart, grain="object", alias="counterpart")],
        where=SpatialRelation(subject=Subject(set="counterpart", grain="object"),
                              region=Cone(center=Subject(set="candidate", grain="object"),
                                          radius=Quantity(value=radius, unit="arcsec"))),
    ))


def _lower_confirm(
    surface: SurfaceScript,
    clause: ConfirmClause,
    *,
    predicate: Predicate | None = None,
) -> ConfirmStep:
    sources = [
        Source(origin=origin, broker=voice.rsplit(":", 1)[-1],
               producer=voice.split(":", 1)[0] if ":" in voice else None)
        for origin in surface.candidates.origins
        # An omitted via is exactly the explicit broker list: no producer voices.
        for voice in (clause.brokers or surface.candidates.effective_brokers)
    ]
    return ConfirmStep(
        voices=sources,
        where=predicate,
        required_agreement=clause.required_agreement,
    )


def _validate_semantics(
    surface: SurfaceScript, semantic_paths: _SemanticPaths, *, base_workflow: WorkflowIR | None = None, graph=None,
) -> None:
    report = validate_surface_semantics(surface, semantic_paths=semantic_paths, base_workflow=base_workflow, graph=graph)
    if report.is_valid:
        return
    first = report.errors[0]
    raise SurfaceLoweringError(
        first.message,
        code=first.code if first.code == "invalid_time_window" else f"ontology_{first.code}",
        clause_index=first.clause_index,
    )


def _signature(
    noun: str,
    producer: str | None,
    channel: str | None,
) -> tuple[str, str | None, str | None]:
    return (
        noun,
        producer.lower() if producer else None,
        channel.lower() if channel else None,
    )


def _requirement_signature(
    surface: SurfaceScript,
    clause: RequirementClause,
    record_types: frozenset[str],
) -> tuple[str, str | None, str | None] | None:
    noun = resolve_record_type(clause.product, record_types)
    if noun is None:
        return None
    if noun == "lightcurve" and clause.method is not None:
        return _signature(noun, "alertissimo", None)
    return _signature(noun, clause.source, clause.via or surface.candidates.broker)


def _intrinsic_where_records(surface, predicate, graph, record_types):
    if surface.provider_selection is not None:
        return ()
    from alertissimo.orchestration.validation import intrinsic_discovery_selectors
    selectors = intrinsic_discovery_selectors(predicate, graph)
    if not selectors:
        return ()
    try:
        step, _ = _candidate_operation(surface, record_types=record_types)
    except SurfaceLoweringError:
        return ()
    if not is_semantic_search(step):
        return ()
    return tuple(path.partition(".")[0] for path in sorted(selectors))


def _intrinsic_where_owns(reference, records):
    for record in records:
        noun, _, qualifier = record.partition("@")
        producer, _, channel = qualifier.partition(":")
        if (reference.noun == noun and reference.producer in (None, producer)
            and reference.channel in (None, channel)):
            return True
    return False


def _implicit_requirements_from_where(
    surface: SurfaceScript,
    clause: WhereClause,
    *,
    record_types: frozenset[str],
    graph: CapabilityGraph | None = None,
) -> tuple[RequirementClause, ...]:
    from .expression import contains_collection_expression, parse_expression
    from alertissimo.orchestration.ir.predicates import contains_container_reference
    predicate = _semantic_predicate(clause.condition, record_types=record_types, clause_index=0)
    collection = (contains_collection_expression(parse_expression(clause.condition))
                  or contains_container_reference(predicate))
    requirements: list[RequirementClause] = []
    references = tuple(iter_semantic_references(predicate))
    intrinsic_records = _intrinsic_where_records(surface, predicate, graph, record_types) if graph is not None else ()
    for ref in extract_semantic_record_references(clause.condition, record_types):
        if _intrinsic_where_owns(ref, intrinsic_records):
            continue
        if ref.noun == "lightcurve" and ref.producer == "alertissimo":
            continue  # Local products cannot induce provider retrievals.
        if ref.noun in {"measurement", "summary"}:
            # Existing predicates use discovery or already-requested material.
            # Explicit Gets must not silently change the underlying calls.
            continue
        if graph is not None:
            from alertissimo.orchestration.validation import component_output_matches
            try:
                probe = _lower_requirement(surface, RequirementClause(product=ref.noun, via=ref.channel),
                                           clause_index=0, record_types=record_types)
            except SurfaceLoweringError:
                probe = None
            if isinstance(probe, EnrichStep):
                calls = tuple(call for source in probe.sources
                              for recipe in graph.query_recipes(op=probe.op, broker=source.broker, origin=source.origin)
                              for call in recipe.calls)
                components = tuple(reference.model_copy(update={"field_path": reference.field_path.split(".")[0]})
                                   for reference in references if reference.semantic_type == ref.noun and reference.field_path)
                if any(any(not call.required and any(component_output_matches(probe, f, component) for f in call.outputs)
                           for call in calls)
                       and not any(call.required and any(component_output_matches(probe, f, component) for f in call.outputs)
                                   for call in calls) for component in components):
                    continue  # No new implicit retrieval for unguaranteed component material.
        producer = None if ref.noun == "classification" and ref.producer == "headline" else ref.producer
        if (collection and ref.noun == "lightcurve"
            and len(surface.candidates.origins) == 1
            and producer == surface.candidates.origins[0]):
            # lightcurve@<origin>:<broker> is preserved by Get.sources plus the
            # unchanged predicate. It is not a method request on the Get itself.
            # Multiple origins or other producers cannot use this equivalence.
            producer = None
        requirement = RequirementClause(
            product=ref.noun, source=producer,
            via=ref.channel,
        )
        try:
            step = _lower_requirement(
                surface, RequirementClause(product=ref.noun),
                clause_index=0, record_types=record_types,
            )
        except SurfaceLoweringError:
            continue
        if isinstance(step, EnrichStep):
            requirements.append(requirement)
    return tuple(requirements)


def _same_retrieval(previous, requested, index):
    if not isinstance(previous, EnrichStep) or not isinstance(requested, EnrichStep):
        return False
    ignore = {"required_components", "where"}
    if (isinstance(previous, RetrieveClassificationStep) and previous.evidence_for is not None
        and previous.evidence_for < index):
        # A canonical population fetch still puts the classification product
        # in the result. Its condition owner does not change the requested Get.
        ignore.add("evidence_for")
    return previous.model_dump(exclude=ignore) == requested.model_dump(exclude=ignore)


def _append_requirement_step(steps, step, *, protected_prefix=0):
    if step in steps and not isinstance(step, DeriveLightcurveStep):
        return
    if isinstance(step, EnrichStep):
        if any(_same_retrieval(previous, step, index)
               and set(step.required_components) <= set(previous.required_components)
               for index, previous in enumerate(steps)):
            return
        for index in range(len(steps) - 1, protected_prefix - 1, -1):
            previous = steps[index]
            if not isinstance(previous, EnrichStep):
                break
            if _same_retrieval(previous, step, index):
                components = tuple(dict.fromkeys(previous.required_components + step.required_components))
                steps[index] = type(previous).model_validate({**previous.model_dump(), "required_components": components})
                return
    steps.append(step)


def _retrieval_component(reference: SemanticReference) -> SemanticReference:
    root = reference.field_path.split(".", 1)[0]
    if (reference.semantic_type != "summary" and not output_taxon_path(reference.ontology_path)
        and renamed_output_path(f"{reference.qualified_record_type}.{root}") is None):
        return reference.model_copy(update={"field_path": root})
    return reference


def _require_referenced_components(workflow: WorkflowIR, graph: CapabilityGraph, *, protected_prefix: int = 0) -> WorkflowIR:
    """Strengthen existing, unexecuted retrievals; never schedule another Get."""
    steps = list(workflow.steps)
    origins = {endpoint.origin for endpoint in graph.endpoint_capabilities}
    population_start = 0
    changed = False
    for index, step in enumerate(steps):
        if isinstance(step, RetrievePopulationStep) or isinstance(step, EnrichStep) and step.target is not None:
            population_start = index
        predicate = step.condition
        if predicate is None or isinstance(step, ConfirmStep):
            continue
        for reference in iter_semantic_references(predicate):
            if (not reference.field_path or classification_derived_reference(reference)
                or reference.semantic_type == "lightcurve" and reference.producer == "alertissimo"):
                continue
            component = _retrieval_component(reference)
            for owner_index in range(index if isinstance(step, EnrichStep) else index - 1, population_start - 1, -1):
                owner = steps[owner_index]
                if not isinstance(owner, EnrichStep) or owner.op != "get_" + reference.semantic_type:
                    continue
                if owner.sources and not any(
                    (reference.channel in (None, s.broker) or s.broker is None) and
                    (reference.semantic_type not in {"lightcurve", "measurement"} or reference.producer not in origins
                     or s.origin in (None, reference.producer))
                    for s in owner.sources
                ):
                    continue
                producer = getattr(owner, "classifier", None) or getattr(owner, "catalog", None)
                if producer is not None and reference.producer not in (None, producer):
                    continue
                recipes = tuple(r for r in graph.query_recipes(op=owner.op)
                                if (not owner.sources or any(s.broker in (None, r.broker) and s.origin in (None, r.origin)
                                                             for s in owner.sources)))
                if not recipes:
                    continue  # Legacy field evidence is not an owned recipe to strengthen.
                if component not in owner.required_components:
                    if owner_index >= protected_prefix and workflow.dsl_version >= 3:
                        steps[owner_index] = type(owner).model_validate({
                            **owner.model_dump(), "required_components": owner.required_components + (component,),
                        })
                        changed = True
                break
    return WorkflowIR.model_validate({**workflow.model_dump(), "steps": steps}) if changed else workflow


def _require_components(compilation, graph, *, protected_prefix=0):
    if not any(isinstance(step, EnrichStep) for step in compilation.workflow.steps):
        return compilation
    if not any(step.condition is not None for step in compilation.workflow.steps[protected_prefix:]):
        return compilation
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    workflow = _require_referenced_components(compilation.workflow, graph or build_capability_graph(), protected_prefix=protected_prefix)
    return SurfaceCompilation(workflow=workflow, view=compilation.view)


def lower_surface(
    surface: SurfaceScript,
    *,
    semantic_paths: _SemanticPaths | None = None,
    graph: CapabilityGraph | None = None,
    name: str | None = None,
) -> SurfaceCompilation:
    """Lower ontology-valid surface intent into scientific IR plus view metadata."""
    if graph is None:
        from alertissimo.data_layer.runtime.capability_graph import build_capability_graph

        graph = build_capability_graph()
    semantic_model = semantic_paths or _semantic_path_model()
    _validate_semantics(surface, semantic_model, graph=graph)
    from .named import is_named_program, lower_named
    if is_named_program(surface):
        return lower_named(surface, semantic_model, graph, name)
    return _lower_surface_intent(
        surface, record_types=semantic_model.record_types, name=name,
        semantic_paths=semantic_model, graph=graph,
    )


def _lower_delivery(surface: SurfaceScript) -> list[MonitorStep | ExportStep | NotifyStep]:
    monitor = []
    actions = []
    for index, clause in enumerate(surface.clauses):
        if isinstance(clause, MonitorClause):
            try:
                interval = _duration(clause.duration) if clause.duration is not None else None
                monitor.append(MonitorStep(mode=clause.mode, interval=interval))
            except (OverflowError, ValueError) as error:
                raise SurfaceLoweringError(
                    "monitor batch requires a representable positive duration",
                    code="invalid_monitor_interval", clause_index=index,
                ) from error
        elif isinstance(clause, ExportClause):
            actions.append(ExportStep(format=clause.format, destination=clause.path))
        elif isinstance(clause, NotifyClause):
            actions.append(NotifyStep(channel="email", recipient=clause.email))
    return monitor + actions


def _condition_completions(
    steps, predicate, graph, surface, record_types, *, population=False, full_classification=False, protected_prefix=0,
):
    """Find targeted retrievals that can supply missing condition material."""
    from alertissimo.orchestration.ir.predicates import ExistsPredicate
    from alertissimo.orchestration.validation import (
        classification_material_capabilities, initial_material_gaps, predicate_material_gaps, validate_step_capabilities,
    )

    if graph is None:
        return ()
    references = tuple(dict.fromkeys(iter_semantic_references(predicate)))
    origins = surface.candidates.origins
    groups = {}
    for ref in references:
        if ref.channel == "alertissimo" or ref.producer == "alertissimo" or cone_separation_reference(ref):
            continue
        producer = ref.producer if ref.semantic_type in {"classification", "crossmatch"} else None
        if headline_reference(ref) or (ref.semantic_type == "classification" and full_classification):
            producer = None
        groups.setdefault((ref.semantic_type, producer, ref.channel), []).append(ref)

    completions = []
    for (noun, producer, channel), refs in groups.items():
        try:
            retrieval = _lower_requirement(
                surface, RequirementClause(product=noun, source=producer, via=channel),
                clause_index=0, record_types=record_types,
            )
        except SurfaceLoweringError as error:
            if error.code != "unmapped_requirement_type":
                raise
            continue
        if not isinstance(retrieval, EnrichStep):
            continue
        for source in retrieval.sources:
            fields = graph.fields_for_source(source.origin, source.broker, noun)
            # A product acquired later in the program cannot prove material for
            # this condition. Nor can discovery from a different pair do so.
            prefix = []
            promotable = []
            for index, item in enumerate(steps):
                if not isinstance(item, (RetrievePopulationStep, EnrichStep)):
                    continue
                matching = [entry for entry in item.sources if entry.broker in (None, source.broker)
                            and entry.origin in (None, source.origin)]
                if matching:
                    owned = item.model_copy(update={"sources": matching})
                    prefix.append(owned)
                    if index >= protected_prefix and isinstance(owned, EnrichStep) and owned.op == retrieval.op:
                        promotable.append(owned)
            selected_classifications = ()
            if noun == "classification" and channel is None and not population:
                selected_classifications = tuple(
                    item.model_copy(update={"sources": matching})
                    for item in steps if isinstance(item, RetrieveClassificationStep)
                    and item.evidence_for is None
                    and (matching := [entry for entry in item.sources if entry.origin in (None, source.origin)])
                )
            components = []
            for ref in refs:
                if noun in {"summary", "measurement", "lightcurve"} and ref.producer in origins:
                    if source.origin != ref.producer:
                        continue
                question = ExistsPredicate(reference=ref)
                if selected_classifications and not initial_material_gaps(
                    question, selected_classifications, graph, allow_parameters=True,
                ):
                    continue  # The condition can read the classification already chosen by the program.
                if predicate_material_gaps(question, fields, broker=source.broker, allow_parameters=True):
                    continue
                material = prefix
                if headline_reference(ref) or noun in {"measurement", "lightcurve"} and contains_collection_predicate(predicate):
                    # Search rows may show individual detections without a
                    # complete history. Identity-bound lookup can supply one.
                    material = [item for item in prefix if not is_search(item)]
                    if headline_reference(ref):
                        material = [item for item in material if isinstance(item, EnrichStep)]
                if population and noun == "classification":
                    components.append(ref)
                    continue
                if not initial_material_gaps(question, material, graph, allow_parameters=True):
                    continue
                if ref.field_path and not classification_derived_reference(ref) and any(
                    initial_material_gaps(question, (owner,), graph, allow_parameters=True)
                    and validate_step_capabilities(owner.model_copy(update={
                        "required_components": (*owner.required_components, _retrieval_component(ref)),
                    }), graph).status == "supported"
                    for owner in promotable
                    if getattr(owner, "classifier", None) in (None, producer) and getattr(owner, "catalog", None) in (None, producer)
                ):
                    # The canonical reference pass strengthens this occurrence
                    # without scheduling another retrieval.
                    continue
                components.append(ref)
            if not components:
                continue
            required = tuple(ref for ref in components if ref.field_path and not classification_derived_reference(ref))
            probe = retrieval.model_copy(update={"sources": [source], "required_components": required})
            if (isinstance(probe, RetrieveClassificationStep) and classification_material_capabilities(probe, tuple(prefix), graph)
                or validate_step_capabilities(probe, graph).status == "supported"):
                completions.append(probe)
            elif noun == "summary":
                raise SurfaceLoweringError(
                    f"{source.broker}/{source.origin} cannot complete summary fields: "
                    + ", ".join(ref.field_path for ref in components),
                    code="summary_completion_unavailable",
                )
    for item in (*steps, *completions):
        if not isinstance(item, RetrieveClassificationStep) or item.classifier is None:
            continue
        for source in item.sources:
            producers = {ref.producer for ref in references
                         if ref.semantic_type == "classification" and ref.channel in (None, source.broker)
                         and ref.producer not in (None, "headline")}
            if len(producers) > 1:
                raise SurfaceLoweringError(
                    "classification evidence would replace a different producer on the same source",
                    code="conflicting_classification_producers",
                )
    return tuple(completions)


def _append_condition(steps, predicate, graph, surface, record_types, *, protected_prefix=0):
    if predicate is None:
        return
    completions = _condition_completions(
        steps, predicate, graph, surface, record_types, protected_prefix=protected_prefix,
    )
    target = len(steps) + len(completions)
    steps.extend(item.model_copy(update={"evidence_for": target}) for item in completions)
    steps.append(PruneStep(where=predicate))


def _append_filter(steps, surface, clause, *, record_types, graph, index, protected_prefix=0):
    if clause.provider_selection is not None:
        queries = _native_queries(clause.provider_selection, _candidate_sources(surface), clause_index=index)
        steps.append(PruneStep(where=and_predicates(queries)))
    if clause.condition is not None:
        predicate = _semantic_predicate(clause.condition, record_types=record_types, clause_index=index)
        _append_condition(steps, predicate, graph, surface, record_types, protected_prefix=protected_prefix)


def _owns_conjunct(step: RetrieveStep, node: Predicate) -> bool:
    if isinstance(node, NativeQuery):
        return node.source in step.sources
    if is_search(step) and contains_collection_predicate(node):
        return False
    if isinstance(step, RetrievePopulationStep) and any(
        cone_separation_reference(ref) for ref in iter_semantic_references(node)
    ):
        # Cone distances are derived after provider normalization and cannot
        # participate in the provider route's material or recency proof.
        return False
    return all(_owns_conjunct(step, child) for child in predicate_children(node))


def _canonical_steps(steps, *, protected_prefix=0):
    """Combine adjacent prunes, then fold the conjuncts a retrieval can evaluate."""
    result = list(steps[:protected_prefix])
    indices = {index: index for index in range(protected_prefix)}
    groups = []
    for index in range(protected_prefix, len(steps)):
        step = steps[index]
        if isinstance(step, PruneStep) and groups and isinstance(groups[-1][0], PruneStep):
            prior, owners = groups[-1]
            groups[-1] = (PruneStep(where=and_predicates((prior.where, step.where))), (*owners, index))
        else:
            groups.append((step, (index,)))
    for step, owners in groups:
        where = getattr(step, "where", None)
        previous = result[-1] if len(result) > protected_prefix else None
        if isinstance(step, PruneStep) and isinstance(previous, (RetrievePopulationStep, EnrichStep)):
            moved = [node for node in conjuncts(where) if _owns_conjunct(previous, node)]
            retained = [node for node in conjuncts(where) if not _owns_conjunct(previous, node)]
            if moved:
                eligible = and_predicates(moved)
                if isinstance(previous, EnrichStep):
                    noun = previous.op.removeprefix("get_")
                    channels = {source.broker for source in previous.sources}
                    if len(channels) == 1 and None not in channels and not any(
                        isinstance(item, (DeriveStep, MatchStep))
                        or isinstance(item, EnrichStep) and item.op == previous.op
                        or isinstance(item, RetrievePopulationStep) and item.semantic_type == noun
                        for item in result[:-1]
                    ):
                        eligible = qualify_unscoped_references(eligible, noun, next(iter(channels)))
                merged = canonical_predicate(and_predicates((previous.where, eligible)))
                result[-1] = previous.model_copy(update={"where": merged})
                for owner in owners:
                    indices[owner] = (len(result) - 1 if any(
                        _owns_conjunct(previous, node) for node in conjuncts(steps[owner].where)
                    ) else len(result))
                if retained:
                    result.append(PruneStep(where=canonical_predicate(and_predicates(retained))))
                continue
        for owner in owners:
            indices[owner] = len(result)
        result.append(step.model_copy(update={"where": canonical_predicate(where)}) if where is not None else step)
    for index in range(protected_prefix, len(result)):
        step = result[index]
        if isinstance(step, EnrichStep) and step.evidence_for is not None:
            result[index] = step.model_copy(update={"evidence_for": indices[step.evidence_for]})
    return result


def _append_retrieval_native_condition(steps, surface, clause, index):
    if clause.provider_selection is None:
        return
    owner = next(step for step in reversed(steps) if not isinstance(step, PruneStep))
    if not isinstance(owner, RetrieveStep):
        raise SurfaceLoweringError("native where requires a retrieval clause",
                                   code="unsupported_provider_selection", clause_index=index)
    queries = _native_queries(clause.provider_selection, _candidate_sources(surface), clause_index=index)
    steps.append(PruneStep(where=and_predicates(queries)))


def _initial_classification_condition(surface, candidate, consumed, record_types, graph):
    """Canonicalize the initial class question without crossing a selection."""
    from alertissimo.orchestration.validation import intrinsic_discovery_selectors

    if not is_search(candidate) or candidate.native_query is not None:
        return None, None

    def is_class_question(predicate):
        return predicate is not None and (
            any(classification_derived_reference(ref) for ref in iter_semantic_references(predicate))
            or bool(graph and intrinsic_discovery_selectors(predicate, graph))
        )

    if candidate.condition is not None:
        return (candidate.condition, None) if is_class_question(candidate.condition) else (None, None)
    for index, clause in enumerate(surface.clauses):
        if index in consumed or isinstance(clause, (OrderByClause, ExportClause, MonitorClause, NotifyClause)):
            continue
        if (isinstance(clause, RequirementClause) and clause.product == "classification"
            and clause.predicates and not (clause.via or clause.brokers or clause.method)
            and clause.provider_selection is None):
            return _scoped_requirement_predicate(
                surface, clause, noun="classification", record_types=record_types,
                clause_index=index, default_channel=False,
            ), index
        if isinstance(clause, FilterClause) and clause.condition is not None and clause.provider_selection is None:
            predicate = _semantic_predicate(clause.condition, record_types=record_types, clause_index=index)
            if is_class_question(predicate):
                return predicate, index
        break
    return None, None


def _lower_surface_intent(
    surface: SurfaceScript, *, record_types: frozenset[str], name: str | None = None,
    stop_before: tuple[str, str | None, str | None] | None = None,
    semantic_paths=None, graph: CapabilityGraph | None = None,
) -> SurfaceCompilation:
    """Lower the search and each subsequent selection at its authored position."""
    semantic_paths = semantic_paths or _semantic_path_model()
    candidate, consumed = _candidate_operation(surface, record_types=record_types)
    initial, initial_clause = (None, None) if stop_before is not None else _initial_classification_condition(
        surface, candidate, consumed, record_types, graph,
    )
    if initial_clause is not None:
        consumed = consumed | {initial_clause}
        candidate = _replace_condition(candidate, initial)
    provider_filter = None
    condition = candidate.condition
    local = None
    if candidate.native_query is not None and (is_lookup(candidate) or is_cone(candidate) or candidate.interval is not None):
        provider_filter = and_predicates(candidate.native_queries)
        local = condition
        candidate = _replace_condition(candidate, None, keep_native=False)
    elif is_lookup(candidate):
        local = condition
        candidate = _replace_condition(candidate, None)
    elif condition is not None and candidate.native_query is not None:
        local = condition
        candidate = _replace_condition(candidate, None)
    elif condition is not None and any(cone_separation_reference(ref) for ref in iter_semantic_references(condition)):
        local = condition
        candidate = _replace_condition(candidate, None)
    elif condition is not None and graph is not None and initial is None:
        from alertissimo.orchestration.validation import initial_material_gaps

        if contains_collection_predicate(condition) or initial_material_gaps(condition, (candidate,), graph, discovery_only=True):
            local = condition
            root = _replace_condition(candidate, None)
            try:
                candidate = _initial_evidence_candidate(root, condition, graph)
            except SurfaceLoweringError:
                candidate = root  # Admission checks whether discovery can supply this population.
    if is_search(candidate) and graph is not None and (
        candidate.native_query is None and candidate.condition is None
    ):
        # Only a condition preceding every other selection can be used as a
        # discovery superset. Keep the complete condition at its authored stage.
        first = next((clause for clause in surface.clauses
                      if isinstance(clause, (FilterClause, LatestClause, ConfirmClause, MatchClause))
                      or isinstance(clause, RequirementClause) and clause.predicates), None)
        question = None
        if isinstance(first, RequirementClause):
            noun = resolve_record_type(first.product, record_types)
            question = _scoped_requirement_predicate(
                surface, first, noun=noun, record_types=record_types, clause_index=surface.clauses.index(first),
            )
        elif isinstance(first, (FilterClause, LatestClause)) and first.condition is not None:
            question = _semantic_predicate(first.condition, record_types=record_types,
                                           clause_index=surface.clauses.index(first))
        if question is not None:
            probe, = _monitor_admission_steps(surface, (candidate,))
            from alertissimo.orchestration.validation import validate_step_capabilities
            bounded = is_cone(probe) or probe.interval is not None
            needs_population = validate_step_capabilities(probe, graph).status != "supported"
            narrows_class = any(ref.semantic_type == "classification" for ref in iter_semantic_references(question))
            can_narrow_scoped = isinstance(first, RequirementClause) and (
                not bounded or not any(classification_derived_reference(ref) for ref in iter_semantic_references(question))
            )
            can_narrow_latest = isinstance(first, LatestClause) and all(
                ref.semantic_type == "summary" for ref in iter_semantic_references(question)
            )
            if can_narrow_scoped or can_narrow_latest or needs_population or (narrows_class and not bounded):
                try:
                    narrowed = _initial_evidence_candidate(probe, question, graph)
                    candidate = _replace_condition(candidate, narrowed.condition)
                except SurfaceLoweringError:
                    if not bounded and (needs_population or narrows_class):
                        raise  # An unaudited condition cannot turn into a full archive scan.
    steps = [candidate]
    if initial is not None and local is None:
        requirement = surface.clauses[initial_clause] if initial_clause is not None else None
        completions = _condition_completions(
            steps, initial, graph, surface, record_types, population=True,
            full_classification=isinstance(requirement, RequirementClause) and requirement.source is None,
        )
        steps.extend(step.model_copy(update={"evidence_for": 0}) for step in completions)
    if provider_filter is not None:
        steps.append(PruneStep(where=provider_filter))
    _append_condition(steps, local, graph, surface, record_types)
    view = ResultViewSpec()
    for index, clause in enumerate(surface.clauses):
        if index in consumed or isinstance(clause, (WhereClause, ExportClause, MonitorClause, NotifyClause)):
            continue
        if isinstance(clause, OrderByClause):
            view = ResultViewSpec(order_by=tuple(ResultOrderSpec(
                expression=resolve_order_reference(key.expression, surface, semantic_paths), direction=key.direction,
            ) for key in clause.keys))
        elif isinstance(clause, RequirementClause):
            for requirement in clause.broker_requirements():
                signature = _requirement_signature(surface, requirement, record_types)
                if signature is None:
                    raise SurfaceLoweringError("requirement must resolve to one ontology record type before lowering",
                                               code="unresolved_requirement", clause_index=index)
                if signature == stop_before:
                    return SurfaceCompilation(workflow=WorkflowIR(steps=_canonical_steps(steps), name=name), view=view)
                for step in _lower_requirements(
                    surface, requirement, clause_index=index, record_types=record_types,
                    semantic_paths=semantic_paths, graph=graph,
                ):
                    if isinstance(step, (ClassifyStep, DeriveStep)):
                        _append_derived_step(steps, step, surface, graph)
                    else:
                        _append_requirement_step(steps, step)
            if clause.predicates:
                scoped = _scoped_requirement_predicate(
                    surface, clause, noun=signature[0], record_types=record_types, clause_index=index,
                )
                _append_condition(steps, scoped, graph, surface, record_types)
            _append_retrieval_native_condition(steps, surface, clause, index)
        elif isinstance(clause, FilterClause):
            _append_filter(steps, surface, clause, record_types=record_types, graph=graph, index=index)
        elif isinstance(clause, LatestClause):
            if clause.condition is not None:
                predicate = _semantic_predicate(clause.condition, record_types=record_types, clause_index=index)
                _append_condition(steps, predicate, graph, surface, record_types)
            steps.append(RecencyStep(count=clause.count))
        elif isinstance(clause, ConfirmClause):
            predicate = (_semantic_predicate(clause.condition, record_types=record_types, clause_index=index)
                         if clause.condition else None)
            steps.append(_lower_confirm(surface, clause, predicate=predicate))
        elif isinstance(clause, MatchClause):
            _append_match(steps, surface, clause, clause_index=index)
        elif isinstance(clause, RankedByClause):
            raise SurfaceLoweringError(RANKED_BY_BETA_MESSAGE, code="ranking_semantics_deferred", clause_index=index)
    if stop_before is not None:
        raise SurfaceLoweringError("requirement has no emitted retrieval occurrence in this workflow",
                                   code="missing_requirement_occurrence")
    delivery = _lower_delivery(surface)
    if is_search(steps[0]) and steps[0].native_query is None and any(
        isinstance(step, MonitorStep) and step.mode == "batch" for step in delivery
    ):
        since = TemporalRelation(
            subject=Subject(grain="measurement"), start=Bound(anchor=Instant(kind="previous_run")),
        )
        root = steps[0]
        steps[0] = root.model_copy(update={"where": and_predicates((root.where, measurement_interval(since)))})
    steps.extend(delivery)
    return _require_components(SurfaceCompilation(
        workflow=WorkflowIR(steps=_canonical_steps(steps), name=name), view=view,
    ), graph)


def _deferred_check_is_lowerable(
    surface: SurfaceScript,
    check: SurfaceCapabilityCheck,
    record_types: frozenset[str],
) -> bool:
    # Executable local matches are supported by their shared runtime contract.
    # A deferred match must not bypass admission merely because it can lower.
    if surface.provider_selection is not None and check.subject == "candidates":
        return True
    if check.subject != "requirement" or check.clause_index is None:
        return False
    clause = surface.clauses[check.clause_index]
    if isinstance(clause, WhereClause):
        return False
    if not isinstance(clause, RequirementClause):
        return False
    noun = resolve_record_type(clause.product, record_types)
    return clause.method is not None or noun in _LOCAL_REQUIREMENTS


def _capability_reason(check):
    """Keep resolver reasons intact while naming the pair in public errors."""
    prefix = f"{check.broker}/{check.origin}: " if check.broker and check.origin else ""
    return check.reason if not prefix or check.reason.startswith(prefix) else prefix + check.reason


def compile_surface(
    surface: SurfaceScript,
    *,
    graph: CapabilityGraph | None = None,
    semantic_paths: _SemanticPaths | None = None,
    name: str | None = None,
) -> SurfaceCompilation:
    """Run ontology + capability validation and lower scientific/view intent."""

    semantic_model = semantic_paths or _semantic_path_model()
    _validate_semantics(surface, semantic_model, graph=graph)
    capability_report = validate_surface_capabilities(
        surface,
        graph=graph,
        semantic_paths=semantic_model,
    )

    if capability_report.unsupported:
        first = capability_report.unsupported[0]
        raise SurfaceLoweringError(
            _capability_reason(first),
            code="unsupported_capability",
            clause_index=first.clause_index,
        )

    for check in capability_report.deferred:
        if not _deferred_check_is_lowerable(
            surface,
            check,
            semantic_model.record_types,
        ):
            raise SurfaceLoweringError(
                _capability_reason(check),
                code="deferred_capability",
                clause_index=check.clause_index,
            )

    return lower_surface(
        surface,
        semantic_paths=semantic_model,
        graph=graph,
        name=name,
    )


def compile_surface_fragment(
    fragment: SurfaceFragment,
    base_workflow: WorkflowIR,
    *,
    graph: CapabilityGraph | None = None,
    semantic_paths: _SemanticPaths | None = None,
    name: str | None = None,
) -> SurfaceCompilation:
    """Lower additional DSL clauses directly onto canonical WorkflowIR intent."""

    if graph is None:
        from alertissimo.data_layer.runtime.capability_graph import build_capability_graph

        graph = build_capability_graph()
    semantic_model = semantic_paths or _semantic_path_model()
    from .named import lower_pair_fragment, pair_context
    if pair_context(base_workflow) is not None:
        return lower_pair_fragment(fragment, base_workflow, semantic_model, graph, name)
    try:
        context = fragment_surface_context(fragment, base_workflow)
    except ValueError as error:
        raise SurfaceLoweringError(
            str(error),
            code="invalid_fragment_base_workflow",
        ) from error

    _validate_semantics(context, semantic_model, base_workflow=base_workflow, graph=graph)
    capability_report = validate_surface_fragment_capabilities(
        fragment,
        base_workflow,
        graph=graph,
        semantic_paths=semantic_model,
    )
    if capability_report.unsupported:
        first = capability_report.unsupported[0]
        raise SurfaceLoweringError(
            _capability_reason(first),
            code="unsupported_capability",
            clause_index=first.clause_index,
        )
    for check in capability_report.deferred:
        if not _deferred_check_is_lowerable(
            context,
            check,
            semantic_model.record_types,
        ):
            raise SurfaceLoweringError(
                _capability_reason(check),
                code="deferred_capability",
                clause_index=check.clause_index,
            )

    return _lower_fragment_intent(
        context, base_workflow, record_types=semantic_model.record_types, name=name,
        semantic_paths=semantic_model, graph=graph,
    )


def _lower_fragment_intent(
    context: SurfaceScript, base_workflow: WorkflowIR, *,
    record_types: frozenset[str], name: str | None = None,
    stop_before: tuple[str, str | None, str | None] | None = None,
    semantic_paths=None, graph: CapabilityGraph | None = None,
) -> SurfaceCompilation:
    """Lower continuation intent using its actual canonical base."""
    confirm_predicates, _ = _confirmation_scope(context, record_types=record_types)
    steps = list(base_workflow.steps)
    view = ResultViewSpec()
    for index, clause in enumerate(context.clauses):
        if isinstance(clause, (MonitorClause, ExportClause, NotifyClause)):
            continue
        if isinstance(clause, OrderByClause):
            view = ResultViewSpec(order_by=tuple(
                ResultOrderSpec(expression=resolve_order_reference(key.expression, context, semantic_paths, base_workflow=base_workflow),
                                direction=key.direction) for key in clause.keys
            ))
            continue
        if isinstance(clause, RequirementClause):
            for requirement in clause.broker_requirements():
                requested = _lower_requirements(
                    context, requirement, clause_index=index, record_types=record_types,
                    semantic_paths=semantic_paths, graph=graph,
                )
                if _requirement_signature(context, requirement, record_types) == stop_before:
                    step = requested[0]
                    prior = next((i for i, previous in enumerate(steps)
                                  if previous == step or _same_retrieval(previous, step, i)), len(steps))
                    prefix = steps[:prior]
                    if not prefix:
                        raise SurfaceLoweringError(
                            "existing retrieval has no earlier discovery context",
                            code="missing_requirement_occurrence",
                        )
                    try:
                        workflow = WorkflowIR(steps=prefix, dsl_version=base_workflow.dsl_version)
                    except ValueError as error:
                        raise SurfaceLoweringError(str(error), code="workflow_language_version") from error
                    return SurfaceCompilation(workflow=workflow, view=view)
                for step in requested:
                    if isinstance(step, (ClassifyStep, DeriveStep)):
                        _append_derived_step(steps, step, context, graph)
                    else:
                        _append_requirement_step(steps, step, protected_prefix=len(base_workflow.steps))
            if clause.predicates:
                noun = resolve_record_type(clause.product, record_types)
                assert noun is not None
                scoped = _scoped_requirement_predicate(
                    context,
                    clause,
                    noun=noun,
                    record_types=record_types,
                    clause_index=index,
                )
                _append_condition(steps, scoped, graph, context, record_types, protected_prefix=len(base_workflow.steps))
            _append_retrieval_native_condition(steps, context, clause, index)
            continue
        if isinstance(clause, FilterClause):
            _append_filter(steps, context, clause, record_types=record_types, graph=graph, index=index,
                           protected_prefix=len(base_workflow.steps))
            continue
        if isinstance(clause, ConfirmClause):
            steps.append(_lower_confirm(context, clause, predicate=confirm_predicates[index]))
            continue
        if isinstance(clause, MatchClause):
            _append_match(steps, context, clause, clause_index=index, protected_prefix=len(base_workflow.steps))
            continue
        if isinstance(clause, RankedByClause):
            raise SurfaceLoweringError(
                RANKED_BY_BETA_MESSAGE,
                code="ranking_semantics_deferred",
                clause_index=index,
            )
        raise SurfaceLoweringError(
            f"unsupported continuation clause {type(clause).__name__}",
            code="invalid_continuation_clause",
            clause_index=index,
        )

    if stop_before is not None:
        raise SurfaceLoweringError(
            "requirement has no emitted retrieval occurrence in this continuation",
            code="missing_requirement_occurrence",
        )
    steps.extend(_lower_delivery(context))
    workflow = WorkflowIR(
        steps=_canonical_steps(steps, protected_prefix=len(base_workflow.steps)),
        name=name if name is not None else base_workflow.name,
        description=base_workflow.description,
    )
    return _require_components(SurfaceCompilation(workflow=workflow, view=view),
                               graph, protected_prefix=len(base_workflow.steps))


def _requirement_prefix(
    surface: SurfaceScript, clause: RequirementClause, *,
    record_types: frozenset[str], base_workflow: WorkflowIR | None = None,
    graph: CapabilityGraph | None = None,
    semantic_paths=None,
):
    """Use the compiler's real occurrence order for discovery-material proof."""
    signature = _requirement_signature(surface, clause, record_types)
    if signature is None:
        raise SurfaceLoweringError("requirement has no canonical signature", code="unresolved_requirement")
    if base_workflow is None:
        compilation = _lower_surface_intent(
            surface, record_types=record_types, stop_before=signature, graph=graph,
            semantic_paths=semantic_paths,
        )
    else:
        compilation = _lower_fragment_intent(
            surface, base_workflow, record_types=record_types, stop_before=signature, graph=graph,
            semantic_paths=semantic_paths,
        )
    return _monitor_admission_steps(surface, compilation.workflow.steps)


def _monitor_admission_steps(surface, steps):
    """Use the provisional first-poll window only while checking provider routes."""
    monitor = next((clause for clause in surface.clauses
                    if isinstance(clause, MonitorClause) and clause.mode == "batch"), None)
    first = steps[0] if steps else None
    if (monitor is not None and is_search(first) and first.native_query is None
        and first.interval is None):
        now = Instant(kind="now")
        relation = TemporalRelation(subject=Subject(grain="measurement"),
                                    start=Bound(anchor=now, offset=-_duration(monitor.duration)),
                                    end=Bound(anchor=now))
        first = first.model_copy(update={"where": and_predicates((first.where, measurement_interval(relation)))})
        return (first, *steps[1:])
    return tuple(steps)


def lower_surface_to_ir(
    surface: SurfaceScript,
    *,
    semantic_paths: _SemanticPaths | None = None,
    graph: CapabilityGraph | None = None,
    name: str | None = None,
) -> WorkflowIR:
    """Compatibility helper for callers that explicitly require WorkflowIR only.

    It refuses to discard an ``order by`` result-view instruction silently.
    """

    compilation = lower_surface(surface, semantic_paths=semantic_paths, graph=graph, name=name)
    if compilation.view.order_by is not None:
        raise SurfaceLoweringError(
            "surface contains result-view intent; use lower_surface() to preserve it",
            code="result_view_present",
        )
    return compilation.workflow


def compile_surface_to_ir(
    surface: SurfaceScript,
    *,
    graph: CapabilityGraph | None = None,
    semantic_paths: _SemanticPaths | None = None,
    name: str | None = None,
) -> WorkflowIR:
    """Compatibility helper for capability-checked WorkflowIR-only callers."""

    compilation = compile_surface(
        surface,
        graph=graph,
        semantic_paths=semantic_paths,
        name=name,
    )
    if compilation.view.order_by is not None:
        raise SurfaceLoweringError(
            "surface contains result-view intent; use compile_surface() to preserve it",
            code="result_view_present",
        )
    return compilation.workflow


__all__ = [
    "SurfaceCompilation",
    "SurfaceLoweringError",
    "compile_surface",
    "compile_surface_fragment",
    "compile_surface_to_ir",
    "lower_surface",
    "lower_surface_to_ir",
]
