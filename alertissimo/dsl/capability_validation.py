"""Read-only capability validation for the declarative DSL surface.

This module bridges an ontology-valid ``SurfaceScript`` to the existing
data-layer ``CapabilityGraph``. It never selects an endpoint, binds parameters,
executes providers. Candidate, selection, and migrated retrieval checks reuse the
orchestration resolver.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD

from enum import Enum
import re
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    SemanticRecordCapability,
    build_capability_graph,
)
from alertissimo.orchestration.ir import ConfirmStep, GetMeasurementStep, GetStep, GetSummaryStep, Predicate, Source, WorkflowIR
from alertissimo.orchestration.validation import (
    _crossmatch_catalog_relation, classification_material_capabilities, collection_workflow_issues,
    predicate_material_gaps, required_material_variants as _required_material_variants, validate_step_capabilities,
)

from .fragment import fragment_surface_context
from .surface import (
    ConfirmClause,
    FilterClause,
    LatestClause,
    MonitorClause,
    MatchClause,
    RankedByClause,
    RANKED_BY_BETA_MESSAGE,
    RequirementClause,
    SurfaceFragment,
    SurfaceScript,
    WhereClause,
)
from .validation import (
    extract_semantic_record_references,
    resolve_record_type,
    validate_surface_semantics,
)


class SurfaceCapabilityValidationError(ValueError):
    """Raised when capability validation is attempted before ontology validity."""


class _SemanticPaths(Protocol):
    record_types: frozenset[str]

    def is_valid(self, semantic_path: str) -> bool: ...


class SurfaceCapabilityStatus(str, Enum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    DEFERRED = "deferred"
    NOT_APPLICABLE = "not_applicable"


class SurfaceCapabilityEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    broker: str
    origin: str
    semantic_record_type: str | None = None
    endpoints: tuple[str, ...] = ()


class SurfaceCapabilityCheck(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    subject: Literal[
        "candidates",
        "requirement",
        "confirm",
        "match_counterpart",
        "match_local",
        "ranking",
        "selection",
    ]
    status: SurfaceCapabilityStatus
    reason: str
    clause_index: int | None = None
    origin: str | None = None
    broker: str | None = None
    semantic_noun: str | None = None
    producer: str | None = None
    channel: str | None = None
    evidence: tuple[SurfaceCapabilityEvidence, ...] = ()


class SurfaceCapabilityReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    checks: tuple[SurfaceCapabilityCheck, ...] = ()

    @property
    def unsupported(self) -> tuple[SurfaceCapabilityCheck, ...]:
        return tuple(
            check
            for check in self.checks
            if check.status is SurfaceCapabilityStatus.UNSUPPORTED
        )

    @property
    def deferred(self) -> tuple[SurfaceCapabilityCheck, ...]:
        return tuple(
            check
            for check in self.checks
            if check.status is SurfaceCapabilityStatus.DEFERRED
        )

    @property
    def status(self) -> SurfaceCapabilityStatus:
        if self.unsupported:
            return SurfaceCapabilityStatus.UNSUPPORTED
        if self.deferred:
            return SurfaceCapabilityStatus.DEFERRED
        if self.checks and all(
            check.status is SurfaceCapabilityStatus.NOT_APPLICABLE
            for check in self.checks
        ):
            return SurfaceCapabilityStatus.NOT_APPLICABLE
        return SurfaceCapabilityStatus.SUPPORTED

    @property
    def is_supported(self) -> bool:
        return self.status is SurfaceCapabilityStatus.SUPPORTED


_DYNAMIC_QUALIFIER = re.compile(r"^\{[^{}]+\}$")
_LOCAL_REQUIREMENTS = frozenset({"color_magnitude", "color_color"})


def _semantic_path_model() -> _SemanticPaths:
    from alertissimo.data_layer.semantic_model import SemanticPathModel

    return SemanticPathModel.from_ontology()


def _semantic_record_parts(
    semantic_record_type: str,
) -> tuple[str, str | None, str | None]:
    noun, at, qualifiers = semantic_record_type.partition("@")
    if not at:
        return noun, None, None
    producer, colon, channel = qualifiers.partition(":")
    return noun, producer or None, (channel or None) if colon else None


def _is_dynamic_qualifier(value: str | None) -> bool:
    return bool(value and _DYNAMIC_QUALIFIER.fullmatch(value))


def _qualifier_relation(
    actual: str | None,
    requested: str | None,
    *,
    fallback: str | None = None,
) -> Literal["exact", "dynamic", "mismatch"]:
    if requested is None:
        return "exact"
    requested = requested.lower()
    if actual is None:
        actual = fallback
    if actual is None:
        return "mismatch"
    actual = actual.lower()
    if actual == requested:
        return "exact"
    if _is_dynamic_qualifier(actual):
        return "dynamic"
    return "mismatch"


def _record_relation(
    record: SemanticRecordCapability,
    *,
    producer: str | None,
    channel: str | None,
) -> Literal["exact", "dynamic", "mismatch"]:
    _, actual_producer, actual_channel = _semantic_record_parts(
        record.semantic_record_type
    )
    producer_relation = _qualifier_relation(actual_producer, producer)
    channel_relation = _qualifier_relation(
        actual_channel,
        channel,
        fallback=record.broker,
    )
    if "mismatch" in (producer_relation, channel_relation):
        return "mismatch"
    if "dynamic" in (producer_relation, channel_relation):
        return "dynamic"
    return "exact"


def _record_evidence(
    records: tuple[SemanticRecordCapability, ...],
) -> tuple[SurfaceCapabilityEvidence, ...]:
    return tuple(
        SurfaceCapabilityEvidence(
            broker=record.broker,
            origin=record.origin,
            semantic_record_type=record.semantic_record_type,
            endpoints=record.endpoints,
        )
        for record in sorted(
            records,
            key=lambda item: (
                item.broker,
                item.origin,
                item.semantic_record_type,
                item.endpoints,
            ),
        )
    )


def _endpoint_evidence(
    endpoints: tuple[EndpointCapability, ...],
) -> tuple[SurfaceCapabilityEvidence, ...]:
    grouped: dict[tuple[str, str], set[str]] = {}
    for endpoint in endpoints:
        grouped.setdefault((endpoint.broker, endpoint.origin), set()).add(
            endpoint.endpoint
        )
    return tuple(
        SurfaceCapabilityEvidence(
            broker=broker,
            origin=origin,
            endpoints=tuple(sorted(names)),
        )
        for (broker, origin), names in sorted(grouped.items())
    )


def _candidate_checks(
    surface: SurfaceScript,
    graph: CapabilityGraph,
    *,
    record_types: frozenset[str],
) -> tuple[SurfaceCapabilityCheck, ...]:
    """Validate the same candidate operation that compilation will emit."""
    # Import lazily: lowering calls this validator before building the workflow.
    # These helpers only construct IR; they never resolve or execute providers.
    from .lowering import SurfaceLoweringError, _candidate_operation, _candidate_sources, _initial_material_predicate, _lower_delivery
    from alertissimo.orchestration.ir.models import SearchStep, TimeContext

    try:
        step, _ = _candidate_operation(surface, record_types=record_types)
        if surface.provider_selection is None and _initial_material_predicate(surface, step) is not None:
            step = step.model_copy(update={"predicate": None})
        if (isinstance(step, SearchStep) and step.provider_selection is None and step.time_context is None
            and any(isinstance(clause, MonitorClause) and clause.mode == "batch" for clause in surface.clauses)):
            monitor = _lower_delivery(surface)[0]
            # Check whether the route can accept a relative window. The runner
            # will anchor each batch to its actual previous run.
            step = step.model_copy(update={"time_context": TimeContext(window=monitor.interval, relative_to="now")})
    except SurfaceLoweringError as error:
        return tuple(
            SurfaceCapabilityCheck(
                subject="candidates", status=SurfaceCapabilityStatus.DEFERRED,
                reason=str(error), clause_index=error.clause_index,
                origin=source.origin, broker=source.broker,
                semantic_noun="summary", channel=source.broker,
            )
            for source in _candidate_sources(surface)
        )

    result = validate_step_capabilities(step, graph)
    return tuple(
        SurfaceCapabilityCheck(
            subject="candidates", status=SurfaceCapabilityStatus(item.status),
            reason=(f"{item.source.broker}/{item.source.origin}: {item.reason}"
                    if item.status != "supported" and item.source is not None
                    else item.reason),
            origin=item.source.origin if item.source is not None else None,
            broker=item.source.broker if item.source is not None else None,
            semantic_noun=result.semantic_type,
            channel=item.source.broker if item.source is not None else None,
            evidence=_endpoint_evidence(item.candidates),
        )
        for item in result.source_results
    )


def _qualified_endpoint_evidence(
    endpoints: tuple[EndpointCapability, ...],
    graph: CapabilityGraph,
    *,
    noun: str,
    producer: str | None,
    channel: str | None,
) -> tuple[SurfaceCapabilityEvidence, ...]:
    """Retain qualified labels while limiting evidence to eligible retrievals."""
    evidence = []
    for record in graph.query_records(semantic_record_noun=noun):
        names = tuple(sorted({
            endpoint.endpoint for endpoint in endpoints
            if (endpoint.broker, endpoint.origin) == (record.broker, record.origin)
            and endpoint.endpoint in record.endpoints
        }))
        relation = _record_relation(record, producer=producer, channel=channel)
        finite_catalogue = (noun == "crossmatch" and relation == "dynamic" and producer is not None
                            and any(_crossmatch_catalog_relation(graph, endpoint, producer) == "exact"
                                    for endpoint in endpoints
                                    if (endpoint.broker, endpoint.origin) == (record.broker, record.origin)
                                    and endpoint.endpoint in names))
        if names and (relation == "exact" or noun == "classification" and relation == "dynamic" or finite_catalogue):
            evidence.append(SurfaceCapabilityEvidence(
                broker=record.broker, origin=record.origin,
                semantic_record_type=record.semantic_record_type, endpoints=names,
            ))
    return tuple(evidence)


def _initial_material_gaps(
    surface: SurfaceScript, predicate: Predicate, *, origin: str, graph: CapabilityGraph,
    record_types: frozenset[str], semantic_paths: _SemanticPaths | None,
) -> tuple[str, ...]:
    """Prove each reference from required material in the compiler's initial IR.

    A field must be available in every route of at least one emitted operation.
    This is equivalent to checking all independent route combinations without
    constructing their Cartesian product. Predicate evaluation stays whole.
    """
    from .lowering import _first_filter_index, _lower_surface_intent
    from alertissimo.orchestration.ir import FilterStep, GetClassificationStep

    initial = surface.model_copy(update={"clauses": surface.clauses[:_first_filter_index(surface)]})
    workflow = _lower_surface_intent(initial, record_types=record_types, graph=graph,
                                    semantic_paths=semantic_paths).workflow
    missing = None
    for index, step in enumerate(workflow.steps):
        if isinstance(step, FilterStep):
            break  # Later refinements/retrievals cannot supply initial material.
        if index != 0 and not isinstance(step, GetClassificationStep):
            continue
        validation = validate_step_capabilities(step, graph)
        variants = [outputs for source in validation.source_results
                    if source.status == "supported" and source.source is not None and source.source.origin == origin
                    for outputs in _required_material_variants(source, graph)]
        absent = {gap for outputs in variants or [()] for gap in predicate_material_gaps(
            predicate, outputs, broker="",  # Field mappings retain their own brokers.
        )}
        missing = absent if missing is None else missing & absent
    return tuple(sorted(missing or ()))


def _retrieval_requirement_checks(
    surface: SurfaceScript,
    clause: RequirementClause,
    *,
    clause_index: int,
    noun: str,
    graph: CapabilityGraph,
    record_types: frozenset[str],
    base_workflow: WorkflowIR | None = None,
    semantic_paths=None,
) -> tuple[SurfaceCapabilityCheck, ...]:
    """Check the exact retrieval emitted by lowering, before endpoint selection."""
    # Pure IR construction; the lazy import avoids the compiler validation cycle.
    from .lowering import (
        SurfaceLoweringError, _candidate_operation, _initial_material_predicate,
        _lower_requirement, _requirement_prefix,
    )

    broker = clause.via or surface.candidates.broker
    try:
        step = _lower_requirement(
            surface, clause, clause_index=clause_index, record_types=record_types,
        )
    except SurfaceLoweringError as error:
        return tuple(
            SurfaceCapabilityCheck(
                subject="requirement", status=SurfaceCapabilityStatus.DEFERRED,
                reason=str(error), clause_index=clause_index,
                origin=origin, broker=broker, semantic_noun=noun,
                producer=clause.source, channel=broker,
            )
            for origin in surface.candidates.origins
        )

    result = validate_step_capabilities(step, graph)
    scheduled_predicate = None
    if noun == "classification" and base_workflow is None:
        try:
            candidate, _ = _candidate_operation(surface, record_types=record_types)
        except SurfaceLoweringError:
            pass  # The candidate capability check retains its original diagnostic.
        else:
            scheduled_predicate = _initial_material_predicate(surface, candidate)
    material = ()
    if noun == "classification" and result.status in {"supported", "deferred"}:
        try:
            earlier = _requirement_prefix(
                surface, clause, record_types=record_types, base_workflow=base_workflow,
                graph=graph,
                semantic_paths=semantic_paths,
            )
        except SurfaceLoweringError:
            # Keep the fresh-call diagnostic when no actual occurrence is proven.
            pass
        else:
            material = classification_material_capabilities(step, earlier, graph)
    if material:
        return tuple(
            SurfaceCapabilityCheck(
                subject="requirement", status=SurfaceCapabilityStatus.SUPPORTED,
                reason="requested classifier is supplied by required discovery material",
                clause_index=clause_index, origin=item.source.origin, broker=item.source.broker,
                semantic_noun=noun, producer=clause.source, channel=broker,
                evidence=tuple(SurfaceCapabilityEvidence(
                    broker=item.endpoint.broker, origin=item.endpoint.origin,
                    semantic_record_type=record, endpoints=(item.endpoint.endpoint,),
                ) for record in item.record_types),
            )
            for item in material
        )

    def retrieval_endpoints(item):
        if noun not in {"classification", "crossmatch"} or not item.recipes:
            return item.candidates
        # Candidate selection identifies a recipe by its primary endpoint.
        # Capability evidence must still expose all required retrieval calls.
        keys = {
            (recipe.broker, recipe.origin, call.endpoint)
            for recipe in item.recipes for call in recipe.calls if call.required
        }
        return tuple(endpoint for endpoint in graph.endpoint_capabilities
                     if (endpoint.broker, endpoint.origin, endpoint.endpoint) in keys)

    def material_gaps(item):
        if scheduled_predicate is None or item.status != "supported":
            return ()
        from alertissimo.orchestration.ir import iter_semantic_references
        channels = {ref.channel for ref in iter_semantic_references(scheduled_predicate)
                    if ref.semantic_type == "classification"}
        if item.source is None or (None not in channels and item.source.broker not in channels):
            return ()
        try:
            return _initial_material_gaps(
                surface, scheduled_predicate, origin=item.source.origin, graph=graph,
                record_types=record_types, semantic_paths=semantic_paths,
            )
        except SurfaceLoweringError as error:
            return (str(error),)

    return tuple(
        SurfaceCapabilityCheck(
            subject="requirement", status=SurfaceCapabilityStatus.DEFERRED if gaps else SurfaceCapabilityStatus(item.status),
            reason=("initial predicate requires material unmapped by its targeted retrieval and required discovery: " + repr(gaps)
                    if gaps else item.reason), clause_index=clause_index,
            origin=item.source.origin if item.source is not None else None,
            broker=item.source.broker if item.source is not None else None,
            semantic_noun=noun, producer=clause.source, channel=broker,
            evidence=(
                _qualified_endpoint_evidence(
                    retrieval_endpoints(item), graph, noun=noun, producer=clause.source, channel=broker,
                ) if noun in {"crossmatch", "classification"} else _endpoint_evidence(item.candidates)
            ),
        )
        for item in result.source_results for gaps in [material_gaps(item)]
    )


def _requirement_checks(
    surface: SurfaceScript,
    clause: RequirementClause,
    *,
    clause_index: int,
    graph: CapabilityGraph,
    record_types: frozenset[str],
    base_workflow: WorkflowIR | None = None,
    semantic_paths=None,
) -> tuple[SurfaceCapabilityCheck, ...]:
    noun = resolve_record_type(clause.product, record_types)
    if noun is None:
        raise SurfaceCapabilityValidationError(
            "capability validation requires ontology-valid requirement nouns"
        )

    broker = clause.via or surface.candidates.broker
    channel = broker

    model = semantic_paths or _semantic_path_model()
    if noun in getattr(model, "abstract_record_types", ()):
        from .lowering import SurfaceLoweringError, _lower_requirements

        try:
            steps = _lower_requirements(
                surface, clause, clause_index=clause_index,
                record_types=record_types, semantic_paths=model, graph=graph,
            )
        except SurfaceLoweringError as error:
            return (SurfaceCapabilityCheck(
                subject="requirement", status=SurfaceCapabilityStatus.UNSUPPORTED,
                reason=str(error), clause_index=clause_index,
                broker=broker, semantic_noun=noun,
            ),)
        endpoints = tuple(
            endpoint for step in steps
            for endpoint in validate_step_capabilities(step, graph).candidates
        )
        return (SurfaceCapabilityCheck(
            subject="requirement", status=SurfaceCapabilityStatus.SUPPORTED,
            reason="all supported broker retrievals in the ontology family: "
                + ", ".join(step.op for step in steps),
            clause_index=clause_index, broker=broker, semantic_noun=noun,
            evidence=_endpoint_evidence(endpoints),
        ),)

    if noun == "lightcurve" and clause.method == LIGHTCURVE_DERIVATION_METHOD:
        return (SurfaceCapabilityCheck(subject="requirement", status=SurfaceCapabilityStatus.SUPPORTED,
            reason=f"{LIGHTCURVE_DERIVATION_METHOD} derives from earlier broker lightcurve material without provider calls",
            clause_index=clause_index, semantic_noun="lightcurve", producer="alertissimo"),)
    if clause.method is not None:
        return tuple(
            SurfaceCapabilityCheck(
                subject="requirement",
                status=SurfaceCapabilityStatus.DEFERRED,
                reason=(
                    "an explicit producing method was requested; local/algorithm "
                    "capabilities are not modeled by the provider CapabilityGraph"
                ),
                clause_index=clause_index,
                origin=origin,
                broker=broker,
                semantic_noun=noun,
                producer=clause.source,
                channel=channel,
            )
            for origin in surface.candidates.origins
        )

    # Reuse canonical lowering to recognize Get operations. Ontology nouns are
    # not duplicated in a second DSL retrieval vocabulary.
    from .lowering import SurfaceLoweringError, _lower_requirement
    try:
        canonical = _lower_requirement(
            surface, RequirementClause(product=noun),
            clause_index=clause_index, record_types=record_types,
        )
    except SurfaceLoweringError:
        canonical = None
    incidental_material = (
        isinstance(canonical, (GetMeasurementStep, GetSummaryStep))
        and isinstance(surface.clauses[clause_index], WhereClause)
    )
    if isinstance(canonical, GetStep) and not incidental_material:
        return _retrieval_requirement_checks(
            surface, clause, clause_index=clause_index, noun=noun,
            graph=graph, record_types=record_types,
            base_workflow=base_workflow,
            semantic_paths=model,
        )

    checks: list[SurfaceCapabilityCheck] = []
    for origin in surface.candidates.origins:
        records = graph.query_records(
            broker=broker,
            origin=origin,
            semantic_record_noun=noun,
        )
        exact = tuple(
            record
            for record in records
            if _record_relation(
                record,
                producer=clause.source,
                channel=channel,
            )
            == "exact"
        )
        dynamic = tuple(
            record
            for record in records
            if _record_relation(
                record,
                producer=clause.source,
                channel=channel,
            )
            == "dynamic"
        )

        if exact:
            status = SurfaceCapabilityStatus.SUPPORTED
            reason = "exact registered semantic-record capability found"
            evidence = _record_evidence(exact)
        else:
            if dynamic:
                status = SurfaceCapabilityStatus.DEFERRED
                reason = (
                    "only a dynamic qualified semantic capability is registered; "
                    "the requested producer/channel cannot be confirmed statically"
                )
                evidence = _record_evidence(dynamic)
            elif noun in _LOCAL_REQUIREMENTS:
                status = SurfaceCapabilityStatus.DEFERRED
                reason = (
                    "the product is locally derivable, but local derivation/input "
                    "capabilities are outside the provider CapabilityGraph"
                )
                evidence = ()
            else:
                status = SurfaceCapabilityStatus.UNSUPPORTED
                reason = "no compatible registered capability found"
                evidence = ()

        checks.append(
            SurfaceCapabilityCheck(
                subject="requirement",
                status=status,
                reason=reason,
                clause_index=clause_index,
                origin=origin,
                broker=broker,
                semantic_noun=noun,
                producer=clause.source,
                channel=channel,
                evidence=evidence,
            )
        )
    return tuple(checks)


def _confirm_checks(
    surface: SurfaceScript,
    clause: ConfirmClause,
    *,
    clause_index: int,
    graph: CapabilityGraph,
    record_types: frozenset[str],
) -> tuple[SurfaceCapabilityCheck, ...]:
    from .lowering import SurfaceLoweringError, _confirmation_scope, _lower_confirm

    try:
        propositions, _ = _confirmation_scope(surface, record_types=record_types)
    except SurfaceLoweringError as error:
        return tuple(SurfaceCapabilityCheck(
            subject="confirm", status=SurfaceCapabilityStatus.DEFERRED,
            reason=str(error), clause_index=error.clause_index, origin=origin,
            broker=voice.rsplit(":", 1)[-1], channel=voice.rsplit(":", 1)[-1],
        ) for origin in surface.candidates.origins
          for voice in (clause.brokers or surface.candidates.effective_brokers))
    predicate = propositions[clause_index]
    step = _lower_confirm(surface, clause, predicate=predicate)
    result = validate_step_capabilities(step, graph)
    if not result.source_results:
        return (SurfaceCapabilityCheck(
            subject="confirm", status=SurfaceCapabilityStatus(result.status),
            reason=result.reason, clause_index=clause_index,
        ),)
    return tuple(SurfaceCapabilityCheck(
        subject="confirm", status=SurfaceCapabilityStatus(item.status),
        reason=(("registered target-bindable object evidence capability found" if predicate is None
                 else "registered target-bindable proposition evidence capability found")
                if item.status == "supported" else item.reason), clause_index=clause_index,
        origin=item.source.origin if item.source else None,
        broker=item.source.broker if item.source else None,
        channel=item.source.broker if item.source else None,
        semantic_noun="summary" if predicate is None else None,
        evidence=_endpoint_evidence(item.candidates),
    ) for item in result.source_results)

def _match_checks(
    surface: SurfaceScript,
    clause: MatchClause,
    *,
    clause_index: int,
    graph: CapabilityGraph,
) -> tuple[SurfaceCapabilityCheck, ...]:
    checks: list[SurfaceCapabilityCheck] = []
    broker = clause.via or surface.candidates.broker
    if clause.counterpart_origin is not None:
        endpoints = graph.query_endpoints(
            broker=broker,
            origin=clause.counterpart_origin,
        )
        checks.append(
            SurfaceCapabilityCheck(
                subject="match_counterpart",
                status=(
                    SurfaceCapabilityStatus.SUPPORTED
                    if endpoints
                    else (SurfaceCapabilityStatus.DEFERRED if clause.counterpart_origin not in {"ztf", "lsst"}
                          else SurfaceCapabilityStatus.UNSUPPORTED)
                ),
                reason=(
                    "registered counterpart source capability found"
                    if endpoints
                    else "no registered counterpart source capability found"
                ),
                clause_index=clause_index,
                origin=clause.counterpart_origin,
                broker=broker,
                channel=broker,
                evidence=_endpoint_evidence(endpoints),
            )
        )

    # Reuse the executor's offline contract, not the existence of a provider.
    # Temporal intent remains deferred; external geometry uses declared cone recipes.
    from .lowering import SurfaceLoweringError, _lower_match
    from alertissimo.orchestration.planner import PlanningError
    from alertissimo.orchestration.matching.match import UnsupportedMatchError, _position_match_contract
    try:
        match = _lower_match(surface, clause, clause_index=clause_index)
        _position_match_contract(match)
        if match.sources:
            from alertissimo.orchestration.planner.planner import _counterpart_plans
            _counterpart_plans(match, graph)
    except (SurfaceLoweringError, UnsupportedMatchError, PlanningError) as error:
        status, reason = SurfaceCapabilityStatus.DEFERRED, str(error)
    else:
        status, reason = SurfaceCapabilityStatus.SUPPORTED, "executable local positional match contract"
    checks.append(
        SurfaceCapabilityCheck(
            subject="match_local",
            status=status,
            reason=reason,
            clause_index=clause_index,
            broker=broker,
        )
    )
    return tuple(checks)


def validate_surface_capabilities(
    surface: SurfaceScript, *, graph: CapabilityGraph | None = None,
    semantic_paths: _SemanticPaths | None = None,
) -> SurfaceCapabilityReport:
    """Validate provider-facing surface intent against registered capabilities."""
    return _validate_surface_capabilities(surface, graph=graph, semantic_paths=semantic_paths)


def _validate_surface_capabilities(
    surface: SurfaceScript,
    *,
    graph: CapabilityGraph | None = None,
    semantic_paths: _SemanticPaths | None = None,
    base_workflow: WorkflowIR | None = None,
) -> SurfaceCapabilityReport:
    """Validate provider-facing surface intent against registered capabilities."""

    semantic_model = semantic_paths or _semantic_path_model()
    semantic_report = validate_surface_semantics(
        surface,
        semantic_paths=semantic_model, base_workflow=base_workflow, graph=graph,
    )
    if not semantic_report.is_valid:
        codes = ", ".join(issue.code for issue in semantic_report.errors)
        raise SurfaceCapabilityValidationError(
            "capability validation requires ontology-valid surface intent"
            + (f" ({codes})" if codes else "")
        )

    from .expression import contains_collection_expression, parse_expression
    from alertissimo.orchestration.ir.predicates import contains_collection_predicate
    collection_clauses = tuple(
        (index, clause) for index, clause in enumerate(surface.clauses)
        if any(contains_collection_expression(parse_expression(condition)) for condition in (
            (clause.condition,) if isinstance(clause, (WhereClause, FilterClause))
            else clause.predicates if isinstance(clause, RequirementClause) else ()))
    )
    capability_graph = graph or build_capability_graph()
    if base_workflow is None:
        from .lowering import _initial_evidence_predicate, _lower_surface_intent, SurfaceLoweringError
        if _initial_evidence_predicate(surface, record_types=semantic_model.record_types, graph=capability_graph) is not None:
            multi_pair = len(surface.candidates.origins) * len(surface.candidates.effective_brokers or (None,)) > 1
            try:
                workflow = _lower_surface_intent(surface, record_types=semantic_model.record_types,
                                                graph=capability_graph, semantic_paths=semantic_model).workflow
                problems = collection_workflow_issues(workflow, capability_graph)
                if problems:
                    return SurfaceCapabilityReport(checks=tuple(SurfaceCapabilityCheck(
                        subject="selection", status=SurfaceCapabilityStatus.DEFERRED,
                        reason=reason, clause_index=index,
                    ) for index, reason in problems))
                checks = []
                confirmations = iter((index, clause) for index, clause in enumerate(surface.clauses)
                                     if isinstance(clause, ConfirmClause))
                for index, step in enumerate(workflow.steps):
                    if isinstance(step, ConfirmStep):
                        clause_index, clause = next(confirmations)
                        checks.extend(_confirm_checks(
                            surface, clause, clause_index=clause_index, graph=capability_graph,
                            record_types=semantic_model.record_types,
                        ))
                        continue
                    if not isinstance(step, GetStep) and index != 0:
                        continue
                    from alertissimo.orchestration.validation import initial_discovery_steps
                    candidates = initial_discovery_steps(workflow, capability_graph) if index == 0 else None
                    source_results = tuple(item for candidate in (candidates or (step,))
                                           for item in validate_step_capabilities(candidate, capability_graph).source_results)
                    for item in source_results:
                        checks.append(SurfaceCapabilityCheck(
                            subject="candidates" if index == 0 else "requirement",
                            status=SurfaceCapabilityStatus(item.status),
                            reason=(f"{item.source.broker}/{item.source.origin}: {item.reason}"
                                    if multi_pair and item.status != "supported" and item.source is not None else item.reason),
                            broker=item.source.broker if item.source else None,
                            origin=item.source.origin if item.source else None,
                            semantic_noun=getattr(step, "op", "").removeprefix("get_"),
                            evidence=_endpoint_evidence(item.candidates),
                        ))
                return SurfaceCapabilityReport(checks=tuple(checks))
            except SurfaceLoweringError as error:
                if error.code in {"initial_evidence_unavailable", "initial_evidence_population_unavailable"}:
                    # Failed material/population proofs retain the specific Get
                    # capability diagnostic, including its catalogue and source
                    # clause, rather than become a generic selection deferral.
                    from .lowering import _first_filter_index
                    failed_requirements = []
                    for index, clause in enumerate(surface.clauses[:_first_filter_index(surface)]):
                        if isinstance(clause, RequirementClause):
                            requirements = clause.broker_requirements()
                        elif isinstance(clause, WhereClause):
                            requirements = tuple(RequirementClause(
                                product=ref.noun, source=ref.producer, via=ref.channel,
                            ) for ref in extract_semantic_record_references(clause.condition, semantic_model.record_types))
                        else:
                            continue
                        for requirement in requirements:
                            failed_requirements.extend(check for check in _requirement_checks(
                                surface, requirement, clause_index=index, graph=capability_graph,
                                record_types=semantic_model.record_types, semantic_paths=semantic_model,
                            ) if check.status in {SurfaceCapabilityStatus.UNSUPPORTED, SurfaceCapabilityStatus.DEFERRED})
                    if failed_requirements:
                        return SurfaceCapabilityReport(checks=tuple(check.model_copy(update={
                            "reason": f"{check.broker}/{check.origin}: {check.reason}",
                        }) if multi_pair and check.broker and check.origin else check for check in failed_requirements))
                return SurfaceCapabilityReport(checks=(SurfaceCapabilityCheck(
                    subject="selection", status=SurfaceCapabilityStatus.DEFERRED,
                    reason=str(error), clause_index=error.clause_index,
                ),))
    collection_checks = []
    if collection_clauses:
        from .lowering import (
            SurfaceLoweringError, _confirmation_scope, _first_filter_index,
            _lower_fragment_intent, _lower_surface_intent,
        )
        try:
            propositions, _ = _confirmation_scope(surface, record_types=semantic_model.record_types)
            for index, predicate in propositions.items():
                if contains_collection_predicate(predicate):
                    collection_checks.append(SurfaceCapabilityCheck(
                        subject="confirm", status=SurfaceCapabilityStatus.DEFERRED, clause_index=index,
                        reason="collection predicates in confirm are not admitted (item 6)",
                    ))
            first_filter = _first_filter_index(surface)
            if not collection_checks and any(isinstance(clause, LatestClause) for clause in surface.clauses):
                collection_checks.extend(SurfaceCapabilityCheck(
                    subject="selection", status=SurfaceCapabilityStatus.DEFERRED, clause_index=index,
                    reason="item 4a: initial collection predicates with latest require complete selection scheduling",
                ) for index, clause in collection_clauses if index < first_filter)
            if not collection_checks:
                kwargs = dict(record_types=semantic_model.record_types, graph=capability_graph, semantic_paths=semantic_model)
                compilation = (_lower_surface_intent(surface, **kwargs) if base_workflow is None else
                               _lower_fragment_intent(surface, base_workflow, **kwargs))
                collection_checks.extend(SurfaceCapabilityCheck(
                    subject="selection", status=SurfaceCapabilityStatus.DEFERRED, reason=f"step_index {index}: {reason}",
                ) for index, reason in collection_workflow_issues(compilation.workflow, capability_graph))
        except SurfaceLoweringError as error:
            collection_checks.append(SurfaceCapabilityCheck(
                subject="selection", status=SurfaceCapabilityStatus.DEFERRED,
                reason=str(error), clause_index=error.clause_index,
            ))
        if collection_checks:
            return SurfaceCapabilityReport(checks=tuple(collection_checks))

    checks: list[SurfaceCapabilityCheck] = list(
        _candidate_checks(surface, capability_graph, record_types=semantic_model.record_types)
    )
    # Reference promotion is scientific IR intent, not a second vocabulary of
    # component capabilities. Inspect the same strengthened retrievals as planning.
    from .lowering import SurfaceLoweringError, _lower_fragment_intent, _lower_surface_intent
    try:
        kwargs = dict(record_types=semantic_model.record_types, graph=capability_graph, semantic_paths=semantic_model)
        component_ir = (_lower_surface_intent(surface, **kwargs) if base_workflow is None else
                        _lower_fragment_intent(surface, base_workflow, **kwargs)).workflow
        # Scalar container existence uses the same occurrence-local material
        # proof as aggregates. Check it before legacy noun/producer admission.
        component_issues = collection_workflow_issues(component_ir, capability_graph)
        if component_issues:
            return SurfaceCapabilityReport(checks=tuple(SurfaceCapabilityCheck(
                subject="selection", status=SurfaceCapabilityStatus.DEFERRED,
                reason=f"step_index {index}: {reason}",
            ) for index, reason in component_issues))
        for step in component_ir.steps:
            if isinstance(step, GetStep) and step.required_components:
                result = validate_step_capabilities(step, capability_graph)
                for item in result.source_results:
                    if item.status != "supported":
                        checks.append(SurfaceCapabilityCheck(
                            subject="requirement", status=SurfaceCapabilityStatus(item.status), reason=item.reason,
                            broker=item.source.broker if item.source else None,
                            origin=item.source.origin if item.source else None,
                            semantic_noun=step.op.removeprefix("get_"),
                        ))
    except SurfaceLoweringError:
        pass  # Existing clause checks retain the original lowering diagnostic.
    checked_requirements: set[tuple[str, str | None, str | None]] = set()
    checked_incidental_references: set[tuple[str, str | None, str | None]] = set()

    for index, clause in enumerate(surface.clauses):
        if isinstance(clause, LatestClause):
            if surface.provider_selection is not None:
                continue  # Admission of the provider selection already covers discovery.
            # Reuse the exact candidate lowering, including predicate scope.
            # This helper performs no capability validation or provider calls.
            from .lowering import SurfaceLoweringError, _candidate_search, _initial_material_predicate

            try:
                step, _ = _candidate_search(surface, record_types=semantic_model.record_types)
                if _initial_material_predicate(surface, step) is not None:
                    step = step.model_copy(update={"predicate": None})
            except SurfaceLoweringError as error:
                checks.append(SurfaceCapabilityCheck(
                    subject="selection", clause_index=index,
                    status=SurfaceCapabilityStatus.DEFERRED, reason=str(error),
                ))
                continue
            result = validate_step_capabilities(step, capability_graph)
            checks.append(SurfaceCapabilityCheck(
                subject="selection", clause_index=index,
                status=SurfaceCapabilityStatus(result.status),
                reason=(result.reason if result.status == "supported" else "; ".join(item.reason for item in result.source_results)),
                semantic_noun="summary", evidence=_endpoint_evidence(result.candidates),
            ))
        elif isinstance(clause, RequirementClause):
            noun = resolve_record_type(clause.product, semantic_model.record_types)
            for requirement in clause.broker_requirements():
                signature = (
                    requirement.product if "." in requirement.product else noun or requirement.product, requirement.source,
                    requirement.via or surface.candidates.broker,
                )
                if signature in checked_requirements:
                    continue
                checked_requirements.add(signature)
                checks.extend(_requirement_checks(
                    surface, requirement, clause_index=index, graph=capability_graph,
                    record_types=semantic_model.record_types, base_workflow=base_workflow,
                    semantic_paths=semantic_model,
                ))
        elif isinstance(clause, WhereClause):
            from .lowering import _intrinsic_where_owns, _intrinsic_where_records, _semantic_predicate
            from alertissimo.orchestration.ir.predicates import contains_container_reference
            predicate = _semantic_predicate(clause.condition, record_types=semantic_model.record_types,
                                             clause_index=index)
            if (contains_collection_expression(parse_expression(clause.condition))
                or contains_container_reference(predicate)):
                # Validate the same requests lowering will emit. Collection
                # material availability was already proved for the whole IR.
                from .lowering import _implicit_requirements_from_where
                requirements = _implicit_requirements_from_where(
                    surface, clause, record_types=semantic_model.record_types,
                    graph=capability_graph,
                )
            else:
                intrinsic_records = _intrinsic_where_records(surface, predicate, capability_graph,
                                                             semantic_model.record_types)
                requirements = tuple(RequirementClause(
                    product=ref.noun, source=ref.producer, via=ref.channel,
                ) for ref in extract_semantic_record_references(
                    clause.condition, semantic_model.record_types,
                ) if not _intrinsic_where_owns(ref, intrinsic_records))
            for requirement in requirements:
                signature = (
                    requirement.product, requirement.source,
                    requirement.via or surface.candidates.broker,
                )
                # Incidental field evidence is not admission of an explicit Get.
                checked = (checked_incidental_references if requirement.product in {"measurement", "summary"}
                           else checked_requirements)
                if signature in checked:
                    continue
                checked.add(signature)
                checks.extend(
                    _requirement_checks(
                        surface, requirement,
                        clause_index=index,
                        graph=capability_graph,
                        record_types=semantic_model.record_types,
                        base_workflow=base_workflow,
                        semantic_paths=semantic_model,
                    )
                )
        elif isinstance(clause, ConfirmClause):
            checks.extend(
                _confirm_checks(
                    surface,
                    clause,
                    clause_index=index,
                    graph=capability_graph,
                    record_types=semantic_model.record_types,
                )
            )
        elif isinstance(clause, MatchClause):
            checks.extend(
                _match_checks(
                    surface,
                    clause,
                    clause_index=index,
                    graph=capability_graph,
                )
            )
        elif isinstance(clause, RankedByClause):
            checks.append(
                SurfaceCapabilityCheck(
                    subject="ranking",
                    status=SurfaceCapabilityStatus.UNSUPPORTED,
                    reason=RANKED_BY_BETA_MESSAGE,
                    clause_index=index,
                )
            )

    return SurfaceCapabilityReport(checks=tuple(checks))


def validate_surface_fragment_capabilities(
    fragment: SurfaceFragment,
    base_workflow: WorkflowIR,
    *,
    graph: CapabilityGraph | None = None,
    semantic_paths: _SemanticPaths | None = None,
) -> SurfaceCapabilityReport:
    """Validate only newly requested capabilities against canonical IR context."""

    context = fragment_surface_context(fragment, base_workflow)
    report = _validate_surface_capabilities(
        context,
        graph=graph,
        semantic_paths=semantic_paths, base_workflow=base_workflow,
    )
    return SurfaceCapabilityReport(
        checks=tuple(check for check in report.checks if check.subject != "candidates")
    )


__all__ = [
    "SurfaceCapabilityCheck",
    "SurfaceCapabilityEvidence",
    "SurfaceCapabilityReport",
    "SurfaceCapabilityStatus",
    "SurfaceCapabilityValidationError",
    "validate_surface_capabilities",
    "validate_surface_fragment_capabilities",
]
