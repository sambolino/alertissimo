"""Read-only bridge from orchestration intent to registered capabilities.

The boundary is deliberately narrow::

    IR operation
        -> orchestration capability bridge
        -> CapabilityGraph
        -> candidate registered endpoint(s)

It answers whether and where the registered system can satisfy provider-facing
intent. It does not select an endpoint, encode arguments, execute requests,
or merge results. In particular, semantic-search criteria are not evidence of
server-side pushdown: this module validates the broad registered operation and
explicit semantic selectors such as a requested classifier or crossmatch catalog.
Required predicate inputs are checked through the existing pure realization rules.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import filters_retrieved_population, without_native_queries, is_search, is_lookup, is_cone, is_semantic_search, is_sql_search, endpoint_time_context, recipe_op, retrieval_sources, with_condition

from dataclasses import dataclass, replace
import re
from typing import Literal

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    FieldMappingCapability,
    canonical_semantic_path,
    semantic_record_noun_matches,
)
from alertissimo.data_layer.runtime.recipes import (
    CallValueSource, ConstantValueSource, EncoderValueSource, RecipeCapability, StepValueSource,
)
from alertissimo.orchestration.confirmation.capability import (
    confirmation_endpoints, classifier_voice_error, reviewed_classifier_voice, voice_predicate,
)
from alertissimo.data_layer.runtime.classification_headline import (
    HeadlinePolicyError, output_taxon_input, classification_material_available, classification_derived_reference,
    load_policy,
)
from alertissimo.data_layer.semantic_model.semantic_paths import output_taxon_path
from alertissimo.orchestration.ir.predicates import (
    Predicate, SemanticReference, BooleanPredicate, and_predicates, cone_separation_reference,
    iter_semantic_references, predicate_requires_reference,
)

from .ir.steps import (
    ActionStep,
    AnalyzeStep,
    RetrievePopulationStep,
    ConfirmStep,
    DeriveStep,
    PruneStep,
    RecencyStep,
    RetrieveClassificationStep,
    RetrieveCrossmatchStep,
    RetrieveCutoutStep,
    RetrieveDataProductStep,
    RetrieveForcedPhotometryStep,
    RetrieveLightcurveStep,
    RetrieveMeasurementStep,
    RetrieveSummaryStep,
    RetrieveSpectrumStep,
    EnrichStep,
    DeriveColorColorStep,
    DeriveColorMagnitudeStep,
    DeriveLightcurveStep,
    MatchStep,
    MonitorStep,
    Step,
)
from .ir.operations import (
    Source,
    TargetSelector,
)
from .ir.models import (
    LIGHTCURVE_DERIVATION_ARRAYS,
    WorkflowIR,
)

ValidationStatus = Literal["supported", "unsupported", "not_applicable", "deferred"]


@dataclass(frozen=True)
class SourceCapabilityResult:
    """Capability evidence for one explicit source (or the unconstrained space)."""

    source: Source | None
    status: ValidationStatus
    candidates: tuple[EndpointCapability, ...]
    reason: str
    recipes: tuple[RecipeCapability, ...] = ()


@dataclass(frozen=True)
class CapabilityValidationResult:
    """Explain provider-capability validation for a single IR step."""

    operation: str
    semantic_type: str | None
    status: ValidationStatus
    source_results: tuple[SourceCapabilityResult, ...]
    reason: str

    @property
    def candidates(self) -> tuple[EndpointCapability, ...]:
        """Return deterministic, de-duplicated candidates across source results."""
        keyed = {
            (item.broker, item.origin, item.endpoint): item
            for result in self.source_results
            for item in result.candidates
        }
        return tuple(keyed[key] for key in sorted(keyed))


@dataclass(frozen=True)
class PopulationMaterialCapability:
    """A required population call proven to deliver the requested records."""

    owner_index: int
    source: Source
    endpoint: EndpointCapability
    record_types: tuple[str, ...]


_FULL_LIGHTCURVE_OPERATIONS = frozenset({"lightcurve", "lightcurve_lookup"})
_GEOMETRIC_SEARCH_OPERATIONS = frozenset(
    {"cone_search", "spatial_search", "catalog_conesearch", "skymap_search"}
)
_CROSSMATCH_RADIUS_OPERATIONS = frozenset({"crossmatch", "catalog_crossmatch"})
_DYNAMIC_QUALIFIER = re.compile(r"^\{[^{}]+\}$")


def _sources(step: Step) -> tuple[Source | None, ...]:
    if not isinstance(step, ConfirmStep) or not retrieval_sources(step):
        return tuple(retrieval_sources(step)) if retrieval_sources(step) else (None,)
    physical = {}
    for source in retrieval_sources(step):
        if (source.producer is not None and source.origin is not None
            and not reviewed_classifier_voice(source.broker, source.origin, source.producer)):
            continue  # This voice abstains here; another candidate survey may admit it.
        physical.setdefault((source.broker, source.origin), Source(
            broker=source.broker, origin=source.origin,
        ))
    return tuple(physical.values())


def _query(
    graph: CapabilityGraph,
    source: Source | None,
    *,
    noun: str | None = None,
    operation: str | None = None,
) -> tuple[EndpointCapability, ...]:
    return graph.query_endpoints(
        broker=source.broker if source else None,
        origin=source.origin if source else None,
        operation_type=operation,
        semantic_record_noun=noun,
    )


@dataclass(frozen=True)
class _CandidateEvidence:
    """Raw semantic matches and the subset compatible with the requested intent."""

    raw: tuple[EndpointCapability, ...]
    compatible: tuple[EndpointCapability, ...]
    empty_status: ValidationStatus = "unsupported"
    empty_reason: str | None = None
    recipes: tuple[RecipeCapability, ...] = ()


def intrinsic_discovery_selectors(predicate: Predicate | None, graph: CapabilityGraph) -> set[str]:
    """Find referenced fields whose population is provided by one qualified endpoint."""
    if predicate is None:
        return set()
    references = tuple(iter_semantic_references(predicate))
    return {
        binding.semantic_path for binding in graph.request_constraint_capabilities
        if binding.parameter is None and any(
            ref.ontology_path == canonical_semantic_path(binding.semantic_path)
            and ref.producer in (None, _semantic_record_producer(binding.semantic_path.partition(".")[0]))
            and ref.channel in (None, binding.broker)
            for ref in references
        )
    }


def _search_recipe_evidence(
    step: RetrievePopulationStep, graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence | None:
    """Recipes own migrated providers; legacy tags cover only the others."""
    declared = graph.query_recipes(
        broker=source.broker if source else None,
        origin=source.origin if source else None,
        op=recipe_op(step),
    )
    intrinsic = intrinsic_discovery_selectors(step.condition, graph) if is_semantic_search(step) else set()
    if intrinsic:
        # A route-specific assertion needs that route for initial discovery,
        # even if the question also has ordinary physical selectors.
        declared = tuple(recipe for recipe in declared
                         if intrinsic <= {binding.semantic_path for binding in recipe.calls[0].predicate_bindings
                                          if binding.parameter is None})
        if not declared:
            return _CandidateEvidence(
                raw=(), compatible=(),
                empty_reason=f"no discovery route for {', '.join(sorted(intrinsic))}",
            )
    if not declared:
        return None
    if step.condition is not None and any(
        classification_derived_reference(ref) for ref in iter_semantic_references(step.condition)
    ):
        return _CandidateEvidence(raw=(), compatible=(), recipes=(), empty_status="deferred",
                                  empty_reason="derived classification discovery requires a bounded population followed by classification retrieval")
    migrated = {(recipe.broker, recipe.origin) for recipe in declared}
    unmigrated = (
        _legacy_candidate_evidence_for_source(step, graph, source).compatible
        if isinstance(step, RetrievePopulationStep) else _raw_candidates_for_source(step, graph, source)
    )
    legacy = tuple(
        endpoint for endpoint in unmigrated
        if (endpoint.broker, endpoint.origin) not in migrated
    )
    endpoints = {
        (endpoint.broker, endpoint.origin, endpoint.endpoint): endpoint
        for endpoint in graph.endpoint_capabilities
    }
    feasible = []
    reasons = []
    raw = list(legacy)
    discovery = "cone" if is_cone(step) else "SQL" if is_sql_search(step) else "semantic search"
    for recipe in declared:
        if (recipe.target_kind or "object") != (step.entity or "object"):
            reasons.append("recipe target kind does not match the population")
            continue
        matching_calls = tuple(
            call for call in recipe.calls if call.required and any(
                semantic_record_noun_matches(output.semantic_record_type, step.semantic_type)
                for output in call.outputs
            )
        )
        if not matching_calls:
            continue
        # Missing temporal proof is relevant only for a recipe that can produce
        # this family. Other families must not turn unsupported into deferred.
        temporal = recipe.time_selection
        if recipe.latest_selection is not None and temporal is None and step.recency is None:
            continue
        context = endpoint_time_context(step)
        if temporal is not None and (context is None or context["mode"] != temporal.mode):
            reasons.append("temporal recipe requires its matching time_context mode")
            continue
        raw.extend(endpoints[(recipe.broker, recipe.origin, call.endpoint)] for call in matching_calls)
        call = recipe.calls[0]
        if call not in matching_calls:
            reasons.append(f"{discovery} discovery call must be required and map the requested record family")
            continue
        if is_cone(step) and temporal is not None and step.condition is not None and any(
            not any((canonical_semantic_path(output.semantic_path) == reference.ontology_path
                     if reference.field_path else semantic_record_noun_matches(output.semantic_record_type, reference.semantic_type))
                    and (reference.producer is None or _semantic_record_producer(output.semantic_record_type) == reference.producer
                         or _DYNAMIC_QUALIFIER.fullmatch(_semantic_record_producer(output.semantic_record_type) or ""))
                    and (reference.channel is None or output.semantic_record_type.partition(":")[2] == reference.channel)
                    for output in call.outputs)
            for reference in iter_semantic_references(step.condition)
        ):
            reasons.append("temporal cone predicates need discovery-call material; apply a later filter after required enrichment")
            continue
        # Activate discovery followed by identity-bound retrievals. Independent
        # calls and dependencies on supplementary results need further evidence.
        if any(
            {parameter.source.call_index for parameter in later.params
             if isinstance(parameter.source, CallValueSource)} != {0}
            for later in recipe.calls[1:]
        ):
            reasons.append(f"{discovery} follow-up calls must consume the discovery identities")
            continue
        paths = set()
        for parameter in call.params:
            value = parameter.source
            sources = (
                tuple(item for _, item in value.inputs)
                if isinstance(value, EncoderValueSource) else (value,)
            )
            paths.update(item.path for item in sources if isinstance(item, StepValueSource))
        if is_cone(step) and not {("ra",), ("dec",), ("radius",)} <= paths:
            reasons.append("cone recipe does not bind all canonical cone coordinates")
            continue
        if is_sql_search(step) and (
            len(recipe.calls) != 1 or ("query",) not in paths
            or "query" not in endpoints[(recipe.broker, recipe.origin, call.endpoint)].binding_roles
        ):
            reasons.append("SQL discovery requires one call with a declared whole-query binding")
            continue
        if (context is not None and ("time_context",) not in paths
            and (temporal is None or temporal.method != "material")):
            reasons.append(f"{discovery} inputs have no declared translation: time_context")
            continue
        endpoint = endpoints[(recipe.broker, recipe.origin, call.endpoint)]
        if ("time_context",) in paths or temporal is not None:
            from alertissimo.data_layer.transforms.temporal import validate_time_context

            if endpoint_time_context(step) is not None:
                try:
                    validate_time_context(endpoint_time_context(step))
                except ValueError as error:
                    reasons.append(f"time_context cannot be translated: {error}")
                    continue
            elif any(
                parameter.parameter in endpoint.required_params
                and (
                    isinstance(parameter.source, StepValueSource) and parameter.source.path == ("time_context",)
                    or isinstance(parameter.source, EncoderValueSource) and any(
                        item.path == ("time_context",) for _, item in parameter.source.inputs
                        if isinstance(item, StepValueSource)
                    )
                )
                for parameter in call.params
            ):
                reasons.append("required physical time parameters need a time_context")
                continue
        predicate_parameters = {item.parameter for item in call.predicate_bindings}
        required_predicates = tuple(
            name for name in endpoint.required_params if name in predicate_parameters
        )
        if required_predicates or None in predicate_parameters:
            # Use the planner's existing pure realization rules. Declaring a
            # possible binding does not prove that this request supplies it.
            # Import lazily to keep validation/planner initialization acyclic.
            from .planner.predicate_realization import realize_predicate

            realization = (realize_predicate(
                step.condition, endpoint=endpoint, graph=graph,
                constraints=call.predicate_bindings, sql_join=call.sql_join,
            ) if step.condition is not None else None)
            if None in predicate_parameters and (realization is None or realization.pushdown is None):
                selector, = call.predicate_bindings
                reasons.append(f"intrinsic discovery requires {selector.semantic_path} = true")
                continue
            params = realization.params if realization is not None else {}
            time_parameters = {
                item.parameter for item in call.params
                if context is not None and isinstance(item.source, StepValueSource)
                and item.source.path == ("time_context",)
            }
            sql_parameters = {item.parameter for item in call.predicate_bindings if item.sql_column is not None}
            # A window can supply a required WHERE parameter without a predicate.
            # An authored SQL predicate must still translate in full; the window
            # must not hide an unsupported leaf behind its own valid condition.
            missing = tuple(
                name for name in required_predicates if name not in params
                and (name not in time_parameters or step.condition is not None and name in sql_parameters)
            )
            if missing:
                domains = {
                    item.parameter: item.values for item in call.predicate_bindings
                    if item.parameter in missing and item.values is not None
                }
                reasons.append(
                    f"required physical parameters {missing!r} have no eligible predicate "
                    "assignment; supply compatible operators, qualifiers, and one "
                    "consistent value through the declared predicate bindings"
                    + (f"; admitted literal values: {domains!r}" if domains else "")
                )
                continue
        if call.sql_join is not None and step.condition is None:
            reasons.append("SQL identity join requires a positive translated condition on its material")
            continue
        feasible.append(recipe)
    compatible = legacy + tuple(
        endpoints[(recipe.broker, recipe.origin, recipe.calls[0].endpoint)]
        for recipe in feasible
    )
    return _CandidateEvidence(
        raw=tuple(raw), compatible=compatible, recipes=tuple(feasible),
        empty_status="deferred" if reasons else "unsupported",
        empty_reason="; ".join(dict.fromkeys(reasons)) or f"no {discovery} recipe produces the requested record family",
    )


def _lookup_recipe_evidence(
    step: RetrievePopulationStep, graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence | None:
    """Resolve the declared input namespace before considering output material."""
    declared = graph.query_recipes(
        broker=source.broker if source else None,
        origin=source.origin if source else None, op=recipe_op(step),
    )
    if not declared:
        return None
    migrated = {(recipe.broker, recipe.origin) for recipe in declared}
    legacy = tuple(
        endpoint for endpoint in _raw_candidates_for_source(step, graph, source)
        if (endpoint.broker, endpoint.origin) not in migrated
        and "target_id" in endpoint.binding_roles
    )
    endpoints = {
        (endpoint.broker, endpoint.origin, endpoint.endpoint): endpoint
        for endpoint in graph.endpoint_capabilities
    }
    choices = [(endpoint, None) for endpoint in legacy]
    raw = list(legacy)
    reasons = []
    for recipe in declared:
        if recipe.target_kind != step.target.kind:
            continue
        if recipe.target_kind not in {"object", "event"}:
            reasons.append("alert lookup recipe activation is deferred pending physical identity evidence")
            continue
        call = recipe.calls[0]
        if not call.required or not any(
            semantic_record_noun_matches(output.semantic_record_type, "summary")
            and output.relative_field_path == "identity.object_id"
            for output in call.outputs
        ):
            continue
        endpoint = endpoints[(recipe.broker, recipe.origin, call.endpoint)]
        raw.append(endpoint)
        if len(recipe.calls) != 1:
            reasons.append("multi-call lookup recipe activation is deferred")
            continue
        if not any(
            isinstance(parameter.source, StepValueSource)
            and parameter.source.path == ("target", "ids")
            for parameter in call.params
        ) or "target_id" not in endpoint.binding_roles:
            reasons.append("lookup recipe does not bind the target identities")
            continue
        if any(isinstance(parameter.source, (CallValueSource, EncoderValueSource)) for parameter in call.params):
            reasons.append("lookup recipes require direct Step inputs")
            continue
        choices.append((endpoint, recipe))
    # Keep the existing singular/plural preference. Equal alternatives remain
    # ambiguous, including two recipes that resolve to the same physical endpoint.
    wants_collection = len(step.target.ids) > 1
    preferred = [
        choice for choice in choices
        if ("target_id" in choice[0].collection_binding_roles) == wants_collection
    ]
    choices = preferred or choices
    return _CandidateEvidence(
        raw=tuple(raw), compatible=tuple(endpoint for endpoint, _ in choices),
        recipes=tuple(recipe for _, recipe in choices if recipe is not None),
        empty_status="deferred" if reasons else "unsupported",
        empty_reason="; ".join(dict.fromkeys(reasons)) or "no lookup recipe supports the requested target kind and identity material",
    )


def _targeted_material_recipe_evidence(
    step: RetrieveLightcurveStep | RetrieveForcedPhotometryStep | RetrieveMeasurementStep | RetrieveSummaryStep,
    graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence | None:
    """Select declared retrievals; supplementary calls remain best effort."""
    declared = graph.query_recipes(
        broker=source.broker if source else None,
        origin=source.origin if source else None, op=recipe_op(step),
    )
    recipe_only = isinstance(step, (RetrieveMeasurementStep, RetrieveSummaryStep))
    if not declared:
        if recipe_only:
            return _CandidateEvidence(
                raw=(), compatible=(), empty_status="unsupported",
                empty_reason=(f"no {step.op} recipe for "
                              f"{source.broker if source else '*'}/{source.origin if source else '*'}"),
            )
        return None
    migrated = {(recipe.broker, recipe.origin) for recipe in declared}
    legacy = () if recipe_only else tuple(
        endpoint for endpoint in _raw_candidates_for_source(step, graph, source)
        if (endpoint.broker, endpoint.origin) not in migrated
    )
    endpoints = {
        (endpoint.broker, endpoint.origin, endpoint.endpoint): endpoint
        for endpoint in graph.endpoint_capabilities
    }
    feasible, reasons = [], []
    raw = list(legacy)
    target_count = len(step.target.ids) if step.target is not None else None
    for recipe in declared:
        first = recipe.calls[0]
        # Forced measurements are mapped as detection/lightcurve material in the
        # current ontology. Their retrieval intent is the authored IR operation.
        noun = step.op.removeprefix("get_") if recipe_only else "lightcurve"
        if isinstance(step, RetrieveSummaryStep) and recipe.target_kind != (step.target.kind if step.target else "object"):
            continue
        if not first.required or not any(
            semantic_record_noun_matches(output.semantic_record_type, noun)
            for output in first.outputs
        ):
            continue
        raw.append(endpoints[(recipe.broker, recipe.origin, first.endpoint)])
        calls = []
        for call in recipe.calls:
            endpoint = endpoints[(recipe.broker, recipe.origin, call.endpoint)]
            paths = {
                parameter.source.path for parameter in call.params
                if isinstance(parameter.source, StepValueSource)
            }
            missing = tuple(
                name for name in ("bands", "time_context")
                if getattr(step, name, None) is not None and (name,) not in paths
            )
            reason = None
            if any(isinstance(parameter.source, (CallValueSource, EncoderValueSource)) for parameter in call.params):
                reason = "photometry recipes require direct Step inputs"
            elif ("target", "ids") not in paths or "target_id" not in endpoint.binding_roles:
                reason = "photometry recipe does not bind the target identities"
            elif missing:
                reason = f"photometry inputs have no declared translation: {missing}"
            elif (
                not call.required and target_count != 1
                and "target_id" not in endpoint.collection_binding_roles
            ):
                # Preserve the existing optional-supplement cardinality policy.
                # Required singular retrievals still use the binder's fan-out.
                reason = "optional photometry call lacks a collection target binding"
            if reason is not None:
                if call.required:
                    reasons.append(f"{recipe.broker}/{recipe.origin}/{call.endpoint}: {reason}")
                    break
                continue
            calls.append(call)
        else:
            feasible.append(replace(recipe, calls=tuple(calls)))
    if isinstance(step, RetrieveSummaryStep):
        from alertissimo.data_layer.semantic_model.semantic_paths import is_summary_feature_path
        requested_features = any(is_summary_feature_path(c.field_path) for c in step.required_components)
        # Prefer the first declared alternative that supplies the requested
        # components. Feature calls require a feature component.
        preferred = {}
        for recipe in feasible:
            if not requested_features and any(
                semantic_record_noun_matches(field.semantic_record_type, "summary")
                and is_summary_feature_path(field.relative_field_path)
                for call in recipe.calls for field in call.outputs
            ):
                continue
            preferred.setdefault((recipe.broker, recipe.origin), recipe)
        feasible = list(preferred.values())
    return _CandidateEvidence(
        raw=tuple(raw), recipes=tuple(feasible),
        compatible=legacy + tuple(
            endpoints[(recipe.broker, recipe.origin, recipe.calls[0].endpoint)]
            for recipe in feasible
        ),
        empty_status="deferred" if reasons else "unsupported",
        empty_reason="; ".join(dict.fromkeys(reasons)) or (
            f"no {step.op} recipe maps requested material" if recipe_only
            else "no photometry recipe maps lightcurve material"
        ),
    )


def _semantic_record_producer(semantic_record_type: str) -> str | None:
    _, at, qualifiers = semantic_record_type.partition("@")
    if not at:
        return None
    producer, _, _ = qualifiers.partition(":")
    return producer or None


def required_material_variants(
    item: SourceCapabilityResult, graph: CapabilityGraph, *, discovery_only: bool = False,
) -> tuple[tuple[FieldMappingCapability, ...], ...]:
    """Inspect each eligible route's required, projected call outputs without choosing one."""
    variants, owned = [], set()
    for recipe in item.recipes:
        owned.add((recipe.broker, recipe.origin, recipe.calls[0].endpoint))
        fields = []
        for call in (recipe.calls[:1] if discovery_only else recipe.calls):
            if not call.required:
                continue
            endpoint, = (endpoint for endpoint in graph.query_endpoints(broker=recipe.broker, origin=recipe.origin)
                         if endpoint.endpoint == call.endpoint)
            outputs = call.outputs
            projection = next((param.source for param in call.params
                               if endpoint.supports_projection and param.parameter == endpoint.projection_param), None)
            if projection is not None:
                if not isinstance(projection, ConstantValueSource) or not isinstance(projection.value, str):
                    continue  # A dynamic projection is not a field-availability proof.
                columns = {column.strip().split(".")[-1] for column in projection.value.split(",")}
                outputs = tuple(field for field in outputs if field.raw_field in columns)
            fields.extend(outputs)
        variants.append(tuple(fields))
    variants.extend(graph.fields_for_endpoint(endpoint.broker, endpoint.origin, endpoint.endpoint)
                    for endpoint in item.candidates
                    if (endpoint.broker, endpoint.origin, endpoint.endpoint) not in owned)
    return tuple(variants) or ((),)


def predicate_material_gaps(
    predicate: Predicate, outputs: tuple[FieldMappingCapability, ...], *, broker: str, allow_parameters: bool = False,
) -> tuple[str, ...]:
    """Inspect call-scoped mapped material without selecting or executing a route."""
    from .ir.predicates import _collection_paths, contains_collection_predicate, iter_aggregate_operands
    collection_pattern = allow_parameters or contains_collection_predicate(predicate)
    collections = {item.reference for item in iter_aggregate_operands(predicate) if item.function == "count"}
    def mapped(reference: SemanticReference) -> bool:
        if classification_material_available(reference, outputs):
            return True
        container = bool(reference.field_path) and not _collection_paths().is_scalar_path(
            reference.qualified_record_type + "." + reference.field_path
        )
        for field in outputs:
            record = field.semantic_record_type
            if not semantic_record_noun_matches(record, reference.semantic_type):
                continue
            producer = _semantic_record_producer(record)
            if reference.producer is not None and producer != reference.producer and not (
                producer is not None and _DYNAMIC_QUALIFIER.fullmatch(producer)
            ):
                continue
            # A material union may contain calls at several brokers. A legacy
            # record's channel belongs to its own field mapping, not its caller.
            channel = record.partition(":")[2] or field.broker or broker
            if reference.channel is not None and reference.channel != channel:
                continue
            if not reference.field_path:
                return True
            declared, requested = field.relative_field_path.split("."), reference.field_path.split(".")
            lengths_match = (len(declared) >= len(requested) if reference in collections or container
                             else len(declared) == len(requested))
            if lengths_match and all(
                actual == wanted or _DYNAMIC_QUALIFIER.fullmatch(actual)
                or collection_pattern and wanted in {"{band}", "{filter}", "{output}", "{positive}", "{reference}"}
                for actual, wanted in zip(declared, requested)
            ):
                return True
        return False

    return tuple(dict.fromkeys(
        ref.qualified_record_type + ("." + ref.field_path if ref.field_path else "")
        for ref in iter_semantic_references(predicate) if not mapped(ref)
    ))


class _InitialEvidencePopulationError(ValueError):
    """No bounded or natively narrowed population for this initial condition."""


def initial_discovery_candidate(
    step, predicate, graph, *, allow_recency=False, defer_cone_classification=False,
):
    """Keep safe conjunctive native narrowing, then verify the whole question."""
    from alertissimo.orchestration.planner.predicate_realization import realize_predicate, discovery_predicate_variants
    from alertissimo.data_layer.runtime.classification_headline import headline_search_predicate
    if is_lookup(step):
        return step
    parts = predicate.operands if isinstance(predicate, BooleanPredicate) and predicate.operator == "and" else (predicate,)
    native, taxon_reasons, admission_reasons = [], [], []
    for part in parts:
        narrowed = part
        if any(classification_derived_reference(ref) for ref in iter_semantic_references(part)):
            if defer_cone_classification and is_cone(step):
                # A cone already supplies its population. Its projected rows
                # need not deliver the material used to resolve a headline.
                continue
            source = retrieval_sources(step)[0] if len(retrieval_sources(step)) == 1 else None
            if source is not None and source.broker and source.origin:
                narrowed, reason = headline_search_predicate(part, broker=source.broker,
                                                           origin=source.origin, graph=graph)
                if narrowed is None:
                    taxon_reasons.append(reason)
                    continue
        probe = with_condition(step, narrowed)
        if allow_recency:
            probe._recency = None  # A route's ability to narrow is independent of its ability to rank.
        validation = validate_step_capabilities(probe, graph)
        if validation.status != "supported" or not validation.candidates:
            admission_reasons.extend(
                result.reason for result in validation.source_results if result.status != "supported"
            )
            continue
        routes = [
            (endpoint, call)
            for result in validation.source_results
            for endpoint in result.candidates
            for call in ([recipe.calls[0] for recipe in result.recipes
                          if recipe.calls[0].endpoint == endpoint.endpoint] or [None])
        ]
        if all(realize_predicate(
            branch, endpoint=endpoint, graph=graph,
            constraints=call.predicate_bindings if call else None,
            sql_join=call.sql_join if call else None,
        ).pushdown is not None
               for endpoint, call in routes for branch in discovery_predicate_variants(narrowed)):
            native.append(narrowed)
    if not native and not is_cone(step) and endpoint_time_context(step) is None and not (allow_recency and step.recency):
        reasons = "; ".join(dict.fromkeys(taxon_reasons or admission_reasons))
        message = "item 4a: initial evidence requires a cone, a supported temporal population or native narrowing"
        raise _InitialEvidencePopulationError(f"{message}. {reasons}" if reasons else message)
    return with_condition(step, and_predicates(native))


def population_routes(workflow, index, graph):
    """Resolve discovery independently of the brokers that serve later steps."""
    step = workflow.steps[index]
    verify_later = workflow.population_evidence_end(index) > index
    if not is_search(step) or step.native_query is not None or (len(step.sources) < 2 and not verify_later):
        return ()
    routes = []
    for source in step.sources:
        candidate = step.model_copy(update={"sources": [source]})
        if verify_later:
            root = with_condition(candidate, None)
            try:
                candidate = initial_discovery_candidate(
                    root, step.condition, graph, allow_recency=True, defer_cone_classification=True,
                )
            except _InitialEvidencePopulationError as error:
                routes.append((candidate, SourceCapabilityResult(source, "deferred", (), str(error))))
                continue
        result = validate_step_capabilities(candidate, graph)
        routes.extend((candidate, item) for item in result.source_results)
    return tuple(routes)


def alternative_discovery_sources(item, supported):
    """A skipped pair needs a different broker covering the same survey."""
    return tuple(other.source.broker for other in supported
                 if other.source.origin == item.source.origin and other.source.broker != item.source.broker)


def _declared_discovery_reason(source, step) -> str | None:
    """A headline class condition names the provider's declared discovery route (D17)."""
    where = getattr(step, "where", None)
    if where is None or not any(
        reference.semantic_type == "classification" and reference.field_path == "best.taxon"
        and reference.producer is None and reference.channel in (None, source.broker)
        for reference in iter_semantic_references(where)
    ):
        return None
    try:
        route = load_policy(source.broker, source.origin).get("discovery") or {}
    except HeadlinePolicyError:
        return None
    return route.get("reason") if route.get("status") == "none" else None


def population_route_note(item, peers, step):
    source = item.source
    reason = item.reason
    # The declared reason explains a missing class search, not other failures.
    if not is_cone(step) and any(cause in reason for cause in (
            "required physical parameters", "taxon discovery", "specialized search populations",
            "requires its matching time_context mode")):
        reason = _declared_discovery_reason(source, step) or reason
    if endpoint_time_context(step) is not None and not is_cone(step) and (
        "required physical parameters" in reason or "no compatible registered endpoint" in reason
    ):
        reason = "no search by time window alone"
    elif endpoint_time_context(step) is None and "requires its matching time_context mode" in reason:
        reason = "this search needs a time window; add `within …`"
    brokers = ", ".join(dict.fromkeys(peers))
    return f"{source.broker}/{source.origin}: {reason}; objects found through {brokers}"


def initial_discovery_steps(workflow, graph):
    """Prove per-pair realization from an existing Search/Get/Filter prefix.

    Recompute exactly the stored native supersets from the full authored question.
    An unrelated later Filter can never waive a Search predicate.
    """
    if not workflow.steps or not is_search(workflow.steps[0]):
        return None
    step = workflow.steps[0]
    if step.native_query is not None or len(retrieval_sources(step)) < 2:
        return None
    boundary = next((index for index, item in enumerate(workflow.steps[1:], 1)
                     if not isinstance(item, EnrichStep)), None)
    if boundary is None or boundary < 2:
        return None
    target = workflow.steps[boundary]
    if not isinstance(target, (PruneStep, EnrichStep)) or target.condition is None:
        return None
    try:
        candidates = tuple(initial_discovery_candidate(
            step.model_copy(update={"sources": [source]}), target.condition, graph,
        ) for source in retrieval_sources(step))
    except _InitialEvidencePopulationError:
        return None
    expected = and_predicates(candidate.condition for candidate in candidates if candidate.condition is not None)
    return candidates if expected == step.condition else None


def initial_material_gaps(predicate, steps, graph, *, discovery_only: bool = False, allow_parameters: bool = False):
    """Missing references after required calls, retaining alternative-route proof.

    A later Filter sees every required call in each completed Step. An early
    discovery residual must request only the primary call's projected material.
    """
    missing = set(predicate_material_gaps(predicate, (), broker="", allow_parameters=allow_parameters))
    for step in steps:
        if not isinstance(step, (RetrievePopulationStep, EnrichStep)):
            continue
        result = validate_step_capabilities(step, graph)
        for source in result.source_results:
            if source.status != "supported":
                continue
            if is_cone(step):
                missing.difference_update(
                    ref.qualified_record_type + "." + ref.field_path
                    for ref in iter_semantic_references(predicate)
                    if cone_separation_reference(ref) and ref.channel in (None, source.source.broker)
                )
            variants = required_material_variants(
                source, graph, discovery_only=discovery_only and is_search(step),
            )
            absent = {gap for fields in variants or ((),)
                      for gap in predicate_material_gaps(predicate, fields, broker="", allow_parameters=allow_parameters)}
            missing.intersection_update(absent)
    return tuple(sorted(missing))


def _classification_recipe_evidence(
    step: RetrieveClassificationStep, graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence | None:
    """Validate every required targeted classification call in an authored recipe."""
    declared = graph.query_recipes(
        broker=source.broker if source else None,
        origin=source.origin if source else None, op=recipe_op(step),
    )
    if not declared:
        return None
    migrated = {(recipe.broker, recipe.origin) for recipe in declared}
    legacy = tuple(
        endpoint for endpoint in _raw_candidates_for_source(step, graph, source)
        if (endpoint.broker, endpoint.origin) not in migrated
    )
    endpoints = {
        (endpoint.broker, endpoint.origin, endpoint.endpoint): endpoint
        for endpoint in graph.endpoint_capabilities
    }
    choices = [(endpoint, None) for endpoint in legacy]
    raw, reasons = list(legacy), []
    for recipe in declared:
        first = recipe.calls[0]
        if not first.required or not any(
            semantic_record_noun_matches(output.semantic_record_type, "classification")
            for output in first.outputs
        ):
            continue
        primary = endpoints[(recipe.broker, recipe.origin, first.endpoint)]
        raw.append(primary)
        selector_proven = step.classifier is None
        for call in recipe.calls:
            endpoint = endpoints[(recipe.broker, recipe.origin, call.endpoint)]
            outputs = tuple(output for output in call.outputs
                            if semantic_record_noun_matches(output.semantic_record_type, "classification"))
            if not call.required or not outputs:
                reasons.append("each classification recipe call must be required and map classification material")
                break
            paths = {
                parameter.source.path for parameter in call.params
                if isinstance(parameter.source, StepValueSource)
            }
            if any(isinstance(parameter.source, (CallValueSource, EncoderValueSource)) for parameter in call.params):
                reasons.append("classification recipes require direct Step inputs on every call")
                break
            if ("target", "ids") not in paths or "target_id" not in endpoint.binding_roles:
                reasons.append("classification recipe does not bind the target identities on every call")
                break
            if step.classifier is None:
                continue
            producers = tuple(_semantic_record_producer(output.semantic_record_type) for output in outputs)
            exact = any(
                producer is not None and producer.lower() == step.classifier.lower()
                for producer in producers
            )
            dynamic = any(
                producer is not None and _DYNAMIC_QUALIFIER.fullmatch(producer)
                for producer in producers
            )
            translated = any(
                isinstance(parameter.source, StepValueSource)
                and parameter.source.path == ("classifier",)
                and parameter.parameter in endpoint.server_filters
                for parameter in call.params
            )
            # A named producer must be proved by the required output union.
            # Complementary calls may supply different model producers; each
            # still needs its own classification material and target proof.
            local_selector = any(
                output.relative_field_path in {"provenance.producer.name", "provenance.producer.id"}
                and (producer := _semantic_record_producer(output.semantic_record_type)) is not None
                and _DYNAMIC_QUALIFIER.fullmatch(producer)
                for output in outputs
            )
            selector_proven |= exact or dynamic and (translated or local_selector)
            if dynamic and not (translated or local_selector) and not exact:
                reasons.append(
                    "requested classifier has only a dynamic producer mapping "
                    "without mapped producer identity or a declared server-filter translation"
                )
                break
        else:
            if selector_proven:
                choices.append((primary, recipe))
    if step.target is not None and len(step.target.ids) > 1:
        collection = [
            choice for choice in choices
            if "target_id" in choice[0].collection_binding_roles
        ]
        choices = collection or choices
    return _CandidateEvidence(
        raw=tuple(raw), compatible=tuple(endpoint for endpoint, _ in choices),
        recipes=tuple(recipe for _, recipe in choices if recipe is not None),
        empty_status="deferred" if reasons else "unsupported",
        empty_reason="; ".join(dict.fromkeys(reasons)) or "no classification recipe maps the requested classifier",
    )


def _classification_endpoint_supports_classifier(
    graph: CapabilityGraph,
    endpoint: EndpointCapability,
    classifier: str,
) -> bool:
    """Check exact/dynamic producer evidence for one classification endpoint."""

    requested = classifier.lower()
    records = (
        record
        for record in graph.records_for_endpoint(
            endpoint.broker, endpoint.origin, endpoint.endpoint
        )
        if semantic_record_noun_matches(record.semantic_record_type, "classification")
    )
    for record in records:
        producer = _semantic_record_producer(record.semantic_record_type)
        if producer is None:
            continue
        if producer.lower() == requested:
            return True
        if _DYNAMIC_QUALIFIER.fullmatch(producer) and (
            "classifier" in endpoint.server_filters or "classifier" in endpoint.params
        ):
            return True
    return False


def _crossmatch_recipe_evidence(
    step: RetrieveCrossmatchStep, graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence | None:
    """Match catalog evidence before preferring a target collection encoding."""
    declared = graph.query_recipes(
        broker=source.broker if source else None,
        origin=source.origin if source else None, op=recipe_op(step),
    )
    if not declared:
        return None
    migrated = {(recipe.broker, recipe.origin) for recipe in declared}
    # Apply legacy compatibility per unmigrated provider. A migrated collection
    # alternative must not hide an unmigrated provider's singular retrieval.
    legacy_results = tuple(
        _legacy_candidate_evidence_for_source(step, graph, Source(broker=broker, origin=origin))
        for broker, origin in sorted({
            (endpoint.broker, endpoint.origin)
            for endpoint in _raw_candidates_for_source(step, graph, source)
            if (endpoint.broker, endpoint.origin) not in migrated
        })
    )
    legacy = tuple(endpoint for result in legacy_results for endpoint in result.compatible)
    endpoints = {
        (endpoint.broker, endpoint.origin, endpoint.endpoint): endpoint
        for endpoint in graph.endpoint_capabilities
    }
    choices = [(endpoint, None) for endpoint in legacy]
    raw = [endpoint for result in legacy_results for endpoint in result.raw]
    reasons = [
        result.empty_reason for result in legacy_results
        if not result.compatible and result.empty_status == "deferred" and result.empty_reason
    ]
    unsupported = [
        result.empty_reason for result in legacy_results
        if not result.compatible and result.empty_status == "unsupported" and result.empty_reason
    ]
    for recipe in declared:
        calls = recipe.calls
        call = calls[0]
        endpoint = endpoints[(recipe.broker, recipe.origin, call.endpoint)]
        raw.append(endpoint)
        positional = {parameter.source.path for parameter in call.params
                      if isinstance(parameter.source, StepValueSource) and parameter.source.path[0] == "candidate"}
        if positional and positional != {("candidate", "summary", "position", "ra"),
                                         ("candidate", "summary", "position", "dec")}:
            reasons.append("positional crossmatch requires both candidate summary coordinates")
            continue
        compatible = True
        for item in calls:
            spec = endpoints[(recipe.broker, recipe.origin, item.endpoint)]
            paths = {p.source.path for p in item.params if isinstance(p.source, StepValueSource)}
            if (not item.required or not any(semantic_record_noun_matches(f.semantic_record_type, "crossmatch")
                                            for f in item.outputs)
                or any(isinstance(p.source, (CallValueSource, EncoderValueSource)) for p in item.params)
                or not positional and (("target", "ids") not in paths or "target_id" not in spec.binding_roles)):
                compatible = False
        if not compatible:
            reasons.append("crossmatch recipe does not bind the target identities or candidate positions to required mapped material")
            continue
        if step.radius is not None and not any(
            isinstance(p.source, StepValueSource) and p.source.path == ("radius",)
            and p.parameter in endpoint.server_filters for p in call.params
        ):
            unsupported.append("no crossmatch recipe can honor the requested radius with a declared server-filter translation")
            continue
        if step.catalog is not None:
            relations = [_crossmatch_catalog_relation(graph, endpoints[(recipe.broker, recipe.origin, c.endpoint)],
                                                     step.catalog) for c in calls]
            if "exact" not in relations:
                if "dynamic" in relations:
                    reasons.append(f"requested crossmatch catalog {step.catalog!r} has only a dynamic producer mapping")
                else:
                    unsupported.append(f"no crossmatch recipe produces requested catalog {step.catalog!r}")
                continue
        choices.append((endpoint, recipe))
    if step.target is not None and len(step.target.ids) > 1:
        collection = [
            choice for choice in choices
            if "target_id" in choice[0].collection_binding_roles
        ]
        choices = collection or choices
    return _CandidateEvidence(
        raw=tuple(raw), compatible=tuple(endpoint for endpoint, _ in choices),
        recipes=tuple(recipe for _, recipe in choices if recipe is not None),
        empty_status="deferred" if reasons else "unsupported",
        empty_reason="; ".join(dict.fromkeys(reasons or unsupported)) or "no crossmatch recipe maps the requested record family",
    )


def _crossmatch_catalog_relation(
    graph: CapabilityGraph,
    endpoint: EndpointCapability,
    catalog: str,
) -> Literal["exact", "dynamic", "mismatch"]:
    requested = catalog.lower()
    dynamic = False
    for record in graph.records_for_endpoint(
        endpoint.broker, endpoint.origin, endpoint.endpoint
    ):
        if not semantic_record_noun_matches(record.semantic_record_type, "crossmatch"):
            continue
        producer = _semantic_record_producer(record.semantic_record_type)
        if producer is None:
            continue
        if producer.lower() == requested:
            return "exact"
        if _DYNAMIC_QUALIFIER.fullmatch(producer):
            dynamic = True
    if dynamic and any(
        item.broker == endpoint.broker and item.origin == endpoint.origin
        and item.semantic_path.startswith("crossmatch@")
        and item.semantic_path.endswith(".provenance.producer.id")
        and item.transform_type == "value_map" and requested in (item.transform_map or {}).values()
        and any(f.raw_ref == item.raw_ref for f in graph.fields_for_endpoint(endpoint.broker, endpoint.origin, endpoint.endpoint))
        for item in graph.transform_capabilities
    ):
        return "exact"
    return "dynamic" if dynamic else "mismatch"


def _product_recipe_evidence(
    step: RetrieveCutoutStep | RetrieveDataProductStep, graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence | None:
    """Separate a bindable physical product call from mapped product material."""
    declared = graph.query_recipes(
        broker=source.broker if source else None,
        origin=source.origin if source else None, op=recipe_op(step),
    )
    if not declared:
        return None
    migrated = {(recipe.broker, recipe.origin) for recipe in declared}
    legacy = tuple(
        endpoint for endpoint in _legacy_candidate_evidence_for_source(step, graph, source).compatible
        if (endpoint.broker, endpoint.origin) not in migrated
    )
    endpoints = {
        (endpoint.broker, endpoint.origin, endpoint.endpoint): endpoint
        for endpoint in graph.endpoint_capabilities
    }
    # The existing staged candidate dependency supplies summary object IDs.
    # Alert IDs must be explicit; they cannot be inferred from an object view.
    target_kind = step.target.kind if step.target is not None else "object"
    choices = [(endpoint, None) for endpoint in legacy]
    raw = list(legacy)
    reasons = ["product target identity namespace is unspecified"] if target_kind is None else []
    for recipe in declared:
        if recipe.target_kind != target_kind:
            continue
        call = recipe.calls[0]
        endpoint = endpoints[(recipe.broker, recipe.origin, call.endpoint)]
        raw.append(endpoint)
        if not call.required or len(recipe.calls) != 1 or any(
            isinstance(parameter.source, (CallValueSource, EncoderValueSource))
            for parameter in call.params
        ):
            reasons.append("product recipes require one required call with direct Step inputs")
            continue
        if not any(
            isinstance(parameter.source, StepValueSource)
            and parameter.source.path == ("target", "ids")
            for parameter in call.params
        ) or "target_id" not in endpoint.binding_roles:
            reasons.append("product recipe does not bind the target identities")
            continue
        if recipe.target_kind == "alert":
            # Existing target_id normalization can complete summary object
            # identity. An alert ID must never become that object identity.
            reasons.append("alert product identity ownership lacks normalization evidence")
            continue
        if not any(
            semantic_record_noun_matches(output.semantic_record_type, "data_product")
            for output in call.outputs
        ):
            reasons.append("product recipe has no mapped data_product material")
            continue
        if endpoint.output_type not in {"object", "array"} or endpoint.output_format_params:
            # The normalizer's named JSON field mappings do not establish a
            # compatible shape for an image URL, binary FITS/AVRO, or a bare
            # image array. A mode/default cannot supply that missing evidence.
            reasons.append("product response shape/mode has no verified mapping compatibility")
            continue
        selectors = ("format", "size") if isinstance(step, RetrieveCutoutStep) else ("product_type",)
        supplied = tuple(name for name in selectors if getattr(step, name) is not None)
        if supplied:
            reasons.append(f"product inputs lack verified response/selector compatibility: {supplied}")
            continue
        choices.append((endpoint, recipe))
    if step.target is not None and len(step.target.ids) > 1:
        collection = [
            choice for choice in choices
            if "target_id" in choice[0].collection_binding_roles
        ]
        choices = collection or choices
    return _CandidateEvidence(
        raw=tuple(raw), compatible=tuple(endpoint for endpoint, _ in choices),
        recipes=tuple(recipe for _, recipe in choices if recipe is not None),
        empty_status="deferred" if reasons else "unsupported",
        empty_reason="; ".join(dict.fromkeys(reasons)) or f"no product recipe accepts target kind {target_kind!r}",
    )


def _crossmatch_endpoint_honors_radius(endpoint: EndpointCapability) -> bool:
    return bool(
        _CROSSMATCH_RADIUS_OPERATIONS.intersection(endpoint.operation_types)
        and "radius" in endpoint.server_filters
    )


def _complete_confirmation_recipe(recipe, predicates, graph):
    """Use this voice's existing, independently object-bound material recipes."""
    calls = list(recipe.calls)
    if any(predicate is not None and predicate_material_gaps(
        predicate, tuple(field for call in calls for field in call.outputs), broker=recipe.broker,
    ) for predicate in predicates):
        references = tuple(dict.fromkeys(
            ref for predicate in predicates if predicate is not None for ref in iter_semantic_references(predicate)
        ))
        for noun in dict.fromkeys(ref.semantic_type for ref in references):
            from .ir.predicates import ExistsPredicate

            fields = tuple(field for call in calls for field in call.outputs)
            missing = tuple(ExistsPredicate(reference=ref) for ref in references if ref.semantic_type == noun
                            and predicate_material_gaps(ExistsPredicate(reference=ref), fields, broker=recipe.broker))
            if not missing:
                continue
            alternatives = tuple(dict.fromkeys(
                option.calls for option in graph.query_recipes(broker=recipe.broker, origin=recipe.origin, op="get_" + noun)
                if option.target_kind in (None, "object") and all(
                    call.required
                    and any(isinstance(param.source, StepValueSource) and param.source.path == ("target", "ids")
                            for param in call.params)
                    and all(isinstance(param.source, ConstantValueSource)
                            or isinstance(param.source, StepValueSource) and param.source.path == ("target", "ids")
                            for param in call.params)
                    for call in option.calls
                ) and not any(predicate_material_gaps(
                    question, tuple(field for call in option.calls for field in call.outputs), broker=recipe.broker,
                ) for question in missing)
            ))
            additions = tuple(dict.fromkeys(tuple(call for call in option if call not in calls)
                                           for option in alternatives))
            minimum = min(map(len, additions), default=0)
            alternatives = tuple(option for option in additions if len(option) == minimum)
            if len(alternatives) != 1:
                return None
            calls.extend(call for call in alternatives[0] if call not in calls)
    return replace(recipe, op="confirm", calls=tuple(calls))


def _confirmation_recipe_evidence(
    step: ConfirmStep, graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence | None:
    # A normalized proposition needs the complete declared classification recipe,
    # including selected summaries. One probability endpoint is not equivalent.
    producer_voice = any(item.producer is not None
                         and (source is None or source.broker in (None, item.broker))
                         and (source is None or source.origin is None or item.origin in (None, source.origin))
                         and (source is None or source.origin is None or reviewed_classifier_voice(
                             source.broker or item.broker, source.origin, item.producer))
                         for item in retrieval_sources(step))
    if producer_voice or step.condition is not None and any(
        classification_derived_reference(ref) for ref in iter_semantic_references(step.condition)
    ):
        retrieval = RetrieveClassificationStep(target=step.target, sources=[
            item for item in _sources(step) if item is not None
        ])
        evidence = _classification_recipe_evidence(retrieval, graph, source)
        if evidence is None:
            return _CandidateEvidence(raw=(), compatible=(), recipes=(),
                                      empty_status="unsupported",
                                      empty_reason="no targeted headline evidence recipe")
        def complete_voices(recipe):
            voices = tuple(item for item in retrieval_sources(step)
                           if item.broker in (None, recipe.broker) and item.origin in (None, recipe.origin)
                           and (item.producer is None or reviewed_classifier_voice(
                               recipe.broker, recipe.origin, item.producer)))
            if retrieval_sources(step) and not voices:
                return None
            predicates = (tuple(voice_predicate(step.condition, item) for item in voices)
                          if voices else (step.condition,))
            return _complete_confirmation_recipe(recipe, predicates, graph)
        recipes = tuple(completed for recipe in evidence.recipes
                        if (completed := complete_voices(recipe)) is not None)
        keys = {(r.broker, r.origin, r.calls[0].endpoint) for r in recipes}
        return replace(evidence,
                       compatible=tuple(e for e in evidence.compatible
                                        if (e.broker, e.origin, e.endpoint) in keys),
                       recipes=tuple(replace(r, op=recipe_op(step)) for r in recipes),
                       empty_reason="classification recipe lacks required proposition material")
    declared = graph.query_recipes(
        broker=source.broker if source else None,
        origin=source.origin if source else None, op=recipe_op(step),
    )
    if not declared:
        return None
    migrated = {(recipe.broker, recipe.origin) for recipe in declared}
    legacy = tuple(
        endpoint for endpoint in _raw_candidates_for_source(step, graph, source)
        if (endpoint.broker, endpoint.origin) not in migrated
    )
    endpoints = {
        (item.broker, item.origin, item.endpoint): item
        for item in graph.endpoint_capabilities
    }
    choices, reasons = [], []
    for recipe in declared:
        call = recipe.calls[0]
        endpoint = endpoints[(recipe.broker, recipe.origin, call.endpoint)]
        if step.target is not None and step.target.kind != "object":
            reasons.append("confirmation recipes require object target identities")
            continue
        if len(recipe.calls) != 1 or not call.required or any(
            isinstance(item.source, (CallValueSource, EncoderValueSource))
            for item in call.params
        ):
            reasons.append("confirmation recipes require one required call with direct Step inputs")
            continue
        if not any(
            isinstance(item.source, StepValueSource)
            and item.source.path == ("target", "ids")
            for item in call.params
        ) or "target_id" not in endpoint.binding_roles:
            reasons.append("confirmation recipe does not bind the candidate identities")
            continue
        choices.append((endpoint, recipe))

    def tier(op):
        return frozenset(
            (recipe.broker, recipe.origin, recipe.calls[0].endpoint)
            for recipe in graph.query_recipes(op=op)
            if (op != "lookup" or recipe.target_kind == "object")
            and recipe.calls[0].required
            and any(
                isinstance(item.source, StepValueSource) and item.source.path == ("target", "ids")
                for item in recipe.calls[0].params
            )
        )

    ranked = confirmation_endpoints(
        graph, broker=source.broker if source else None,
        origin=source.origin if source else None, predicate=step.condition,
        candidates=tuple(endpoint for endpoint, _ in choices),
        lookup_endpoints=tier("lookup"), history_endpoints=tier("get_lightcurve"),
    )
    selected = tuple(recipe for endpoint, recipe in choices if endpoint in ranked)
    if not selected and step.condition is not None and any(
        ref.semantic_type != "classification" for ref in iter_semantic_references(step.condition)
    ):
        witnesses = confirmation_endpoints(
            graph, broker=source.broker if source else None, origin=source.origin if source else None,
            candidates=tuple(endpoint for endpoint, _ in choices),
            lookup_endpoints=tier("lookup"), history_endpoints=tier("get_lightcurve"),
        )
        assembled = tuple(
            (endpoint, completed) for endpoint, recipe in choices if endpoint in witnesses
            and (completed := _complete_confirmation_recipe(recipe, (step.condition,), graph)) is not None
        )
        ranked = tuple(endpoint for endpoint, _ in assembled)
        selected = tuple(recipe for _, recipe in assembled)
    return _CandidateEvidence(
        raw=legacy + tuple(endpoints[(recipe.broker, recipe.origin, recipe.calls[0].endpoint)] for recipe in declared),
        compatible=legacy + ranked, recipes=selected,
        empty_status="deferred" if reasons else "unsupported",
        empty_reason="; ".join(dict.fromkeys(reasons)) or "no confirmation recipe materializes the requested endpoint-local evidence",
    )


def _raw_candidates_for_source(
    step: Step, graph: CapabilityGraph, source: Source | None
) -> tuple[EndpointCapability, ...]:
    if is_lookup(step):
        return _query(
            graph,
            source,
            operation=f"{step.target.kind}_lookup",
        )
    if is_cone(step):
        semantic = _query(graph, source, noun=step.semantic_type)
        return tuple(
            endpoint
            for endpoint in semantic
            if _GEOMETRIC_SEARCH_OPERATIONS.intersection(endpoint.operation_types)
        )
    if is_sql_search(step):
        return _query(graph, source, noun=step.semantic_type, operation="sql_query")
    if is_semantic_search(step):
        semantic = _query(graph, source, noun=step.semantic_type)
        return tuple(
            endpoint
            for endpoint in semantic
            if any(
                (op.endswith("_search") and op not in _GEOMETRIC_SEARCH_OPERATIONS)
                or op.endswith("_filter")
                for op in endpoint.operation_types
            )
        )
    if isinstance(step, ConfirmStep):
        return confirmation_endpoints(
            graph,
            broker=source.broker if source else None,
            origin=source.origin if source else None,
            predicate=step.condition,
        )
    if isinstance(step, RetrieveLightcurveStep):
        return tuple(
            endpoint
            for endpoint in _query(graph, source)
            if _FULL_LIGHTCURVE_OPERATIONS.intersection(endpoint.operation_types)
        )
    if isinstance(step, RetrieveForcedPhotometryStep):
        return _query(graph, source, operation="forced_photometry")
    if isinstance(step, RetrieveClassificationStep):
        candidates = _query(graph, source, noun="classification")
        if step.classifier is None:
            return candidates
        return tuple(
            endpoint
            for endpoint in candidates
            if _classification_endpoint_supports_classifier(
                graph, endpoint, step.classifier
            )
        )
    if isinstance(step, RetrieveCrossmatchStep):
        return _query(graph, source, noun="crossmatch")
    if isinstance(step, RetrieveCutoutStep):
        return _query(graph, source, operation="cutout")
    if isinstance(step, RetrieveDataProductStep):
        return _query(graph, source, operation="data_product_lookup")
    if isinstance(step, RetrieveSpectrumStep):
        return ()
    return ()


def _candidate_evidence_for_source(
    step: Step, graph: CapabilityGraph, source: Source | None
) -> _CandidateEvidence:
    evidence = (_component_recipe_evidence(step, graph, source)
                if isinstance(step, EnrichStep) and step.required_components else
                _operation_candidate_evidence_for_source(step, graph, source))
    if not is_search(step) or step.recency is None or not evidence.compatible:
        return evidence
    compatible, recipes = [], []
    for index, endpoint in enumerate(evidence.compatible):
        binding = graph.latest_selection_for(endpoint.broker, endpoint.origin, endpoint.endpoint)
        recipe_index = index - (len(evidence.compatible) - len(evidence.recipes))
        recipe = evidence.recipes[recipe_index] if recipe_index >= 0 else None
        material_latest = recipe.latest_selection if recipe is not None else None
        binding = material_latest or binding
        if step.semantic_type != "summary" or binding is None:
            continue
        if material_latest is not None and material_latest.history is None and step.condition is not None:
            # The finite-discovery coverage proof precedes local pruning.
            # Summary predicates use SQL discovery instead of thin cone IDs.
            continue
        temporal = recipe.time_selection if recipe is not None else None
        if endpoint_time_context(step) is not None and (
            temporal is None or not temporal.complete
        ):
            continue
        if recipe is not None and (
            recipe.calls[0].latest_selection is None and material_latest is None
            or any(item.parameter in {"page", "offset", "count"} for item in recipe.calls[0].params)
            or len(recipe.calls) > 1 and material_latest is None and (temporal is None or not temporal.complete)
            or any(
                source.path[0] == "selection"
                for call in recipe.calls for item in call.params
                for source in (tuple(value for _, value in item.source.inputs)
                               if isinstance(item.source, EncoderValueSource) else (item.source,))
                if isinstance(source, StepValueSource)
            )
        ):
            continue
        # Predicates are applied to discovery material before supplementary
        # calls. A mapping on another call, or outside an authored projection,
        # cannot establish that this candidate population is fully selected.
        fields = recipe.calls[0].outputs if recipe is not None else graph.fields_for_endpoint(
            endpoint.broker, endpoint.origin, endpoint.endpoint
        )
        if recipe is not None and endpoint.supports_projection:
            projection = next((item.source for item in recipe.calls[0].params
                               if item.parameter == endpoint.projection_param), None)
            if projection is not None:
                if not isinstance(projection, ConstantValueSource) or not isinstance(projection.value, str):
                    continue
                columns = {column.strip().split(".")[-1] for column in projection.value.split(",")}
                fields = tuple(item for item in fields if item.raw_field in columns)
        ranking_fields = recipe.calls[material_latest.call_index].outputs if material_latest is not None else fields
        if (not any(canonical_semantic_path(item.semantic_path) == "summary.identity.object_id" for item in fields)
            or not any(canonical_semantic_path(item.semantic_path) == binding.path for item in ranking_fields)):
            continue
        if step.condition is not None and any(
            not any(
                (canonical_semantic_path(item.semantic_path) == reference.ontology_path
                 if reference.field_path else semantic_record_noun_matches(item.semantic_record_type, reference.semantic_type))
                and (reference.producer is None
                     or _semantic_record_producer(item.semantic_record_type) == reference.producer
                     or _DYNAMIC_QUALIFIER.fullmatch(_semantic_record_producer(item.semantic_record_type) or ""))
                and (reference.channel is None
                     or item.semantic_record_type.partition(":")[2] == reference.channel
                     or ":" not in item.semantic_record_type and endpoint.broker == reference.channel)
                for item in fields
            )
            for reference in iter_semantic_references(step.condition)
        ):
            continue
        compatible.append(endpoint)
        if recipe is not None:
            recipes.append(recipe)
    return replace(
        evidence, compatible=tuple(compatible), recipes=tuple(recipes),
        empty_status="deferred",
        empty_reason="latest requires a declared recency ordering, mapped predicate material, and complete discovery pagination; temporal composites also require complete membership evidence",
    )


def _operation_candidate_evidence_for_source(
    step: Step, graph: CapabilityGraph, source: Source | None
) -> _CandidateEvidence:
    context = endpoint_time_context(step)
    if is_search(step) and context is not None and context["mode"] != "detection" and not any(
        recipe.time_selection is not None and recipe.time_selection.mode == context["mode"]
        for recipe in graph.query_recipes(broker=source.broker if source else None,
                                         origin=source.origin if source else None, op=recipe_op(step))
    ):
        return _CandidateEvidence(
            raw=(), compatible=(), empty_status="deferred",
            empty_reason=f"{context['mode']} within requires a declared candidate-time translation",
        )
    if isinstance(step, ConfirmStep):
        recipes = _confirmation_recipe_evidence(step, graph, source)
        if recipes is not None:
            return recipes
    if isinstance(step, (RetrieveCutoutStep, RetrieveDataProductStep)):
        recipes = _product_recipe_evidence(step, graph, source)
        if recipes is not None:
            return recipes
    if isinstance(step, RetrieveCrossmatchStep):
        recipes = _crossmatch_recipe_evidence(step, graph, source)
        if recipes is not None:
            return recipes
    if isinstance(step, RetrieveClassificationStep):
        recipes = _classification_recipe_evidence(step, graph, source)
        if recipes is not None:
            return recipes
    if is_lookup(step):
        recipes = _lookup_recipe_evidence(step, graph, source)
        if recipes is not None:
            return recipes
    if isinstance(step, RetrievePopulationStep):
        recipes = _search_recipe_evidence(step, graph, source)
        if recipes is not None:
            return recipes
    if isinstance(step, (RetrieveLightcurveStep, RetrieveForcedPhotometryStep, RetrieveMeasurementStep, RetrieveSummaryStep)):
        recipes = _targeted_material_recipe_evidence(step, graph, source)
        if recipes is not None:
            return recipes
    return _legacy_candidate_evidence_for_source(step, graph, source)


def component_output_matches(step: EnrichStep, field: FieldMappingCapability, component: SemanticReference) -> bool:
    """Match an ontology component to this product's own mapped output fields."""
    noun = step.op.removeprefix("get_")
    if not semantic_record_noun_matches(field.semantic_record_type, noun):
        return False
    if component.channel is not None and component.channel != field.broker:
        return False
    if component.producer is not None and component.producer != _semantic_record_producer(field.semantic_record_type) and not _DYNAMIC_QUALIFIER.fullmatch(_semantic_record_producer(field.semantic_record_type) or ""):
        return False
    producer = getattr(step, "classifier", None) or getattr(step, "catalog", None)
    actual_producer = _semantic_record_producer(field.semantic_record_type)
    if producer is not None and actual_producer != producer and not _DYNAMIC_QUALIFIER.fullmatch(actual_producer or ""):
        return False
    if output_taxon_path(component.ontology_path):
        return output_taxon_input(component, field)
    declared, requested = field.relative_field_path.split("."), component.field_path.split(".")
    return len(declared) >= len(requested) and all(
        actual == wanted or _DYNAMIC_QUALIFIER.fullmatch(actual) or _DYNAMIC_QUALIFIER.fullmatch(wanted)
        for actual, wanted in zip(declared, requested)
    )


def _component_recipe_evidence(step: EnrichStep, graph: CapabilityGraph, source: Source | None) -> _CandidateEvidence:
    """Strengthen calls within this operation's recipes; never import calls."""
    declared = graph.query_recipes(broker=source.broker if source else None,
                                   origin=source.origin if source else None, op=recipe_op(step))
    promoted = []
    origins = {endpoint.origin for endpoint in graph.endpoint_capabilities}
    for recipe in declared:
        components = tuple(c for c in step.required_components
                           if c.channel in (None, recipe.broker)
                           and (c.semantic_type not in {"lightcurve", "measurement", "summary"}
                                or c.producer not in origins or c.producer == recipe.origin))
        def outputs(call):
            endpoint = next(e for e in graph.endpoint_capabilities
                            if (e.broker, e.origin, e.endpoint) == (recipe.broker, recipe.origin, call.endpoint))
            projection = next((p.source for p in call.params
                               if endpoint.supports_projection and p.parameter == endpoint.projection_param), None)
            if projection is None:
                return call.outputs
            if not isinstance(projection, ConstantValueSource) or not isinstance(projection.value, str):
                return ()
            columns = {column.strip().split(".")[-1] for column in projection.value.split(",")}
            return tuple(f for f in call.outputs if f.raw_field in columns)
        owners = {component: tuple(index for index, call in enumerate(recipe.calls)
                                   if any(component_output_matches(step, field, component) for field in outputs(call)))
                  for component in components}
        if any(not calls for calls in owners.values()):
            continue
        required = {index for indexes in owners.values() for index in indexes}
        promoted.append(replace(recipe, calls=tuple(
            replace(call, required=True) if index in required else call
            for index, call in enumerate(recipe.calls)
        )))
    reason = (f"{source.broker if source else '*'}/{source.origin if source else '*'}: "
              f"no {step.op} recipe can produce required component(s) {step.required_components!r}")
    if not promoted:
        return _CandidateEvidence(raw=(), compatible=(), empty_reason=reason)
    replacements = {(r.broker, r.origin, r.op, r.alternative_index): r for r in promoted}
    declared_keys = {(r.broker, r.origin, r.op, r.alternative_index) for r in declared}
    adjusted = replace(graph, recipe_capabilities=tuple(
        replacements.get((r.broker, r.origin, r.op, r.alternative_index), r)
        for r in graph.recipe_capabilities
        if (r.broker, r.origin, r.op, r.alternative_index) not in declared_keys
        or (r.broker, r.origin, r.op, r.alternative_index) in replacements
    ))
    evidence = _operation_candidate_evidence_for_source(step, adjusted, source)
    recipes = tuple(r for r in evidence.recipes if (r.broker, r.origin, r.op, r.alternative_index) in replacements)
    keys = {(r.broker, r.origin, r.calls[0].endpoint) for r in recipes}
    candidates = tuple(e for e in evidence.compatible if (e.broker, e.origin, e.endpoint) in keys)
    return replace(evidence, compatible=candidates, recipes=recipes,
                   empty_reason=evidence.empty_reason if evidence.empty_status == "deferred" else reason)


def _legacy_candidate_evidence_for_source(
    step: Step, graph: CapabilityGraph, source: Source | None,
) -> _CandidateEvidence:
    """Compatibility checks for operation/source pairs not yet owned by recipes."""
    raw = _raw_candidates_for_source(step, graph, source)
    compatible = raw
    empty_status: ValidationStatus = "unsupported"
    empty_reason: str | None = None
    target = _target_selector(step)

    if is_semantic_search(step) and raw:
        # Alert/tag/anomaly/geometry aliases describe specialized populations,
        # not a translation of generic semantic discovery. Do not silently pick
        # a parameter-free specialized endpoint as the remaining alternative.
        generic = tuple(item for item in raw if "object_search" in item.operation_types)
        compatible = tuple(item for item in generic if not item.required_params)
        if endpoint_time_context(step) is not None:
            compatible = ()
            empty_reason = "semantic search inputs have no declared recipe translation: criteria/time_context"
        elif not generic:
            empty_reason = "semantic discovery has only specialized search populations; an explicit recipe translation is required"
        elif not compatible:
            required = tuple(sorted({name for item in generic for name in item.required_params}))
            empty_reason = f"semantic discovery requires physical inputs {required!r} with no declared recipe translation"
        if not compatible:
            empty_status = "deferred"

    if is_sql_search(step):
        compatible = tuple(item for item in compatible if "query" in item.binding_roles)
        if raw and not compatible:
            empty_status = "deferred"
            empty_reason = "SQL discovery has no declared whole-query binding; split query parameters require an explicit translation"

    if is_lookup(step):
        compatible = tuple(
            candidate
            for candidate in compatible
            if "target_id" in candidate.binding_roles
        )
        if raw and not compatible:
            empty_reason = (
                f"registered {step.target.kind}-lookup endpoints do not declare "
                "target_id binding"
            )

    if isinstance(step, RetrieveCrossmatchStep):
        if target is not None:
            compatible = tuple(
                candidate
                for candidate in compatible
                if "target_id" in candidate.binding_roles
            )
            if raw and not compatible:
                empty_reason = (
                    "requested crossmatch target cannot be bound by any compatible endpoint"
                )

        if step.radius is not None and compatible:
            compatible = tuple(
                candidate
                for candidate in compatible
                if _crossmatch_endpoint_honors_radius(candidate)
            )
            if not compatible:
                empty_reason = (
                    "no registered crossmatch endpoint can honor the requested radius"
                )

    ids = target.ids if target is not None else None
    if compatible and ids is not None:
        if len(ids) == 1 and is_lookup(step):
            singular = tuple(
                candidate
                for candidate in compatible
                if "target_id" not in candidate.collection_binding_roles
            )
            compatible = singular or compatible
        elif len(ids) > 1:
            collection = tuple(
                candidate
                for candidate in compatible
                if "target_id" in candidate.collection_binding_roles
            )
            # A singular endpoint remains semantically compatible: the binder
            # realizes the explicit plural target as one physical call per ID.
            compatible = collection or compatible

    if isinstance(step, RetrieveCrossmatchStep) and step.catalog is not None and compatible:
        exact: list[EndpointCapability] = []
        dynamic: list[EndpointCapability] = []
        for candidate in compatible:
            relation = _crossmatch_catalog_relation(graph, candidate, step.catalog)
            if relation == "exact":
                exact.append(candidate)
            elif relation == "dynamic":
                dynamic.append(candidate)
        if exact:
            compatible = tuple(exact)
        elif dynamic:
            compatible = ()
            empty_status = "deferred"
            empty_reason = (
                f"requested crossmatch catalog {step.catalog!r} is represented only "
                "by a dynamic producer mapping and cannot be confirmed statically"
            )
        else:
            compatible = ()
            empty_reason = (
                f"no compatible endpoint produces crossmatch catalog {step.catalog!r}"
            )

    return _CandidateEvidence(
        raw=raw,
        compatible=compatible,
        empty_status=empty_status,
        empty_reason=empty_reason,
    )


def _target_selector(step: Step) -> TargetSelector | None:
    target = getattr(step, "target", None)
    return target if isinstance(target, TargetSelector) else None


def candidate_capabilities(
    step: Step, graph: CapabilityGraph
) -> tuple[EndpointCapability, ...]:
    if is_search(step) and step.native_query is not None:
        return validate_step_capabilities(step, graph).candidates
    keyed = {
        (item.broker, item.origin, item.endpoint): item
        for source in _sources(step)
        for item in _candidate_evidence_for_source(step, graph, source).compatible
    }
    return tuple(keyed[key] for key in sorted(keyed))


def provider_selection_issue(kind: str, sources: tuple[Source, ...]) -> str | None:
    """Check the admitted broker and survey scope of an opaque source."""
    brokers = {source.broker for source in sources}
    if len(brokers) != 1 or None in brokers:
        return f"where {kind} requires exactly one explicit broker"
    eligible = {"lasair"} if kind == "topic" else {"lasair", "antares"}
    broker = next(iter(brokers))
    if broker not in eligible:
        if kind == "topic":
            return f"{broker} does not offer topics in Alertissimo; use Lasair"
        return f"{broker} does not offer native queries in Alertissimo; use Lasair or ANTARES"
    if any(source.origin not in {"ztf", "lsst"} for source in sources):
        return f"where {kind} is available for ZTF and LSST"
    if kind == "topic" and len(sources) != 1:
        return "where topic requires the single survey that owns the saved Lasair filter"
    return None


def native_selection_params(text: str, endpoint: EndpointCapability) -> dict:
    from alertissimo.data_layer.transforms.elasticsearch import antares_native_params
    from alertissimo.data_layer.transforms.sql import lasair_native_params

    if endpoint.broker == "lasair":
        return lasair_native_params(text, endpoint.origin)
    return antares_native_params(text)


def has_whole_query_route(step: Step, graph: CapabilityGraph) -> bool:
    """Keep declared v45 whole-query recipes available to migrated SQL intent."""
    if not is_sql_search(step):
        return False
    return all(
        graph.query_recipes(broker=source.broker, origin=source.origin, op="sql_query")
        or any("query" in endpoint.binding_roles for endpoint in graph.query_endpoints(
            broker=source.broker, origin=source.origin, operation_type="sql_query",
        ))
        for source in retrieval_sources(step)
    )


def _native_selection_capabilities(step: RetrievePopulationStep, graph: CapabilityGraph):

    results = []
    for source in retrieval_sources(step):
        selection = step.native_query_for(source.broker, source.origin)
        routes = graph.query_endpoints(broker=source.broker, origin=source.origin,
                                      operation_type="native_search", semantic_record_noun=step.semantic_type)
        if len(routes) != 1:
            reason = "native discovery requires one declared endpoint for the candidate summaries"
        elif is_cone(step) or endpoint_time_context(step) is not None:
            reason = "put spatial and temporal conditions inside the native query"
        elif step.recency is not None and source.broker == "antares":
            reason = "ANTARES native latest requires survey-attributed detection histories"
        else:
            try:
                native_selection_params(selection.text, routes[0])
            except ValueError as error:
                reason = str(error)
            else:
                results.append(SourceCapabilityResult(source, "supported", routes, "matching native discovery route"))
                continue
        results.append(SourceCapabilityResult(source, "unsupported", (), reason))
    failure = next((item.reason for item in results if item.status == "unsupported"), None)
    return CapabilityValidationResult(step.op, step.semantic_type, "unsupported" if failure else "supported",
                                      tuple(results), failure or "matching native discovery routes")


def validate_step_capabilities(
    step: Step, graph: CapabilityGraph
) -> CapabilityValidationResult:
    """Validate one step against provider declarations without any I/O."""
    operation = getattr(step, "op", type(step).__name__)
    semantic_type = getattr(step, "semantic_type", None)
    if filters_retrieved_population(step):
        for query in step.native_queries:
            check = validate_step_capabilities(PruneStep(where=query), graph)
            if check.status != "supported":
                return check
        return validate_step_capabilities(without_native_queries(step), graph)
    if isinstance(step, PruneStep) and step.native_query is not None:
        selection = step.native_query
        issue = provider_selection_issue(("native" if selection.form == "query" else "topic"), tuple(retrieval_sources(step)))
        if issue is None and (("native" if selection.form == "query" else "topic") != "native" or any(source.broker != "lasair" for source in retrieval_sources(step))):
            issue = "the selected broker route cannot evaluate this query against a list of object IDs"
        if issue is None:
            from alertissimo.data_layer.transforms.sql import validate_lasair_native_filter
            try:
                validate_lasair_native_filter(selection.text)
            except ValueError as error:
                issue = str(error)
        if issue is None:
            result = _native_selection_capabilities(RetrievePopulationStep(
                sources=list(retrieval_sources(step)), where=and_predicates(step.native_queries),
            ), graph)
            if result.status != "supported" or all("target_id" in endpoint.binding_roles for endpoint in result.candidates):
                return result
            issue = "native filtering requires an endpoint with an object ID binding"
        return CapabilityValidationResult(operation, "summary", "unsupported", tuple(
            SourceCapabilityResult(source, "unsupported", (), issue) for source in retrieval_sources(step)
        ), issue)
    if is_search(step) and step.native_query is not None and not has_whole_query_route(step, graph):
        kind = "native" if step.native_query.form == "query" else "topic"
        issue = provider_selection_issue(kind, tuple(retrieval_sources(step)))
        if issue is None and kind == "native":
            return _native_selection_capabilities(step, graph)
        if issue is None and kind == "topic":
            if is_cone(step) or endpoint_time_context(step) is not None:
                issue = "put initial spatial and temporal conditions in the saved Lasair filter"
            elif (not re.fullmatch(r"[A-Za-z0-9_.-]{1,249}", step.native_query.text)
                  or step.native_query.text in {".", ".."}):
                issue = "where topic requires the exact Kafka topic name shown by Lasair"
            else:
                source = retrieval_sources(step)[0]
                lookups = tuple(recipe for recipe in graph.query_recipes(
                    broker=source.broker, origin=source.origin, op="lookup",
                ) if recipe.target_kind == "object")
                if lookups:
                    reason = "saved-filter triggers use the broker's object lookup"
                    return CapabilityValidationResult(operation, semantic_type, "supported", (
                        SourceCapabilityResult(source, "supported", (), reason, lookups),
                    ), reason)
                issue = "saved-filter discovery requires an object lookup route"
        status = "unsupported" if issue else "deferred"
        reason = issue or f"not runnable yet: {kind} discovery execution is pending"
        return CapabilityValidationResult(operation, semantic_type, status, tuple(
            SourceCapabilityResult(source, status, (), reason) for source in _sources(step)
        ), reason)
    if isinstance(step, ConfirmStep):
        voice_error = classifier_voice_error(retrieval_sources(step), graph)
        if voice_error is not None:
            return CapabilityValidationResult(operation, semantic_type, "unsupported", (), voice_error)
    from .ir.predicates import contains_collection_predicate
    if contains_collection_predicate(step.condition):
        if isinstance(step, ConfirmStep):
            return CapabilityValidationResult(
                operation, semantic_type, "deferred", (),
                "collection predicates in confirm are not admitted (item 6)",
            )
        if is_search(step) and step.recency is not None:
            return CapabilityValidationResult(
                operation, semantic_type, "deferred", (),
                "item 4a: initial collection predicates with latest require complete selection scheduling",
            )
    if is_lookup(step):
        semantic_type = "summary" if step.target.kind == "object" else "measurement"

    if isinstance(
        step,
        (PruneStep, RecencyStep, DeriveStep, MatchStep, AnalyzeStep, ActionStep),
    ):
        return CapabilityValidationResult(
            operation,
            semantic_type,
            "not_applicable",
            (),
            "provider CapabilityGraph validation does not govern this local/orchestration step",
        )
    if isinstance(step, MonitorStep):
        return CapabilityValidationResult(
            operation,
            semantic_type,
            "deferred",
            (),
            "stream transport capability is not modeled sufficiently in the registry",
        )

    results = []
    for source in _sources(step):
        evidence = _candidate_evidence_for_source(step, graph, source)
        candidates = evidence.compatible
        target = _target_selector(step)
        status: ValidationStatus = "supported" if candidates else evidence.empty_status
        reason = (
            "matching registered endpoint capability found"
            if candidates
            else evidence.empty_reason
            or (
                "no compatible registered endpoint capability found"
            )
        )
        results.append(SourceCapabilityResult(
            source, status, candidates, reason, evidence.recipes,
        ))

    if any(item.status == "unsupported" for item in results):
        overall: ValidationStatus = "unsupported"
    elif any(item.status == "deferred" for item in results):
        overall = "deferred"
    else:
        overall = "supported"

    if overall == "supported":
        overall_reason = "all requested source constraints are supported"
    elif overall == "deferred":
        overall_reason = "one or more requested source constraints require deferred proof"
    else:
        overall_reason = "one or more requested source constraints are unsupported"

    return CapabilityValidationResult(
        operation,
        semantic_type,
        overall,
        tuple(results),
        overall_reason,
    )


def retrieval_record_requirement(step: EnrichStep) -> SemanticReference | None:
    """Describe the material a retrieval may reuse without changing its intent."""
    if getattr(step, "target", None) is not None:
        return None
    if isinstance(step, RetrieveClassificationStep):
        return SemanticReference(
            semantic_type="classification",
            producer=step.classifier,
        )
    if isinstance(step, RetrieveCrossmatchStep):
        if step.radius is not None:
            return None
        return SemanticReference(
            semantic_type="crossmatch",
            producer=step.catalog,
        )
    if isinstance(step, RetrieveLightcurveStep):
        if step.bands is not None or endpoint_time_context(step) is not None:
            return None
        return SemanticReference(semantic_type="lightcurve")
    if isinstance(step, RetrieveMeasurementStep):
        return SemanticReference(semantic_type="measurement")
    if isinstance(step, RetrieveForcedPhotometryStep):
        if step.bands is not None or endpoint_time_context(step) is not None:
            return None
        return SemanticReference(semantic_type="forced_photometry")
    if isinstance(step, RetrieveSpectrumStep):
        if endpoint_time_context(step) is not None:
            return None
        return SemanticReference(semantic_type="spectrum")
    if isinstance(step, RetrieveDataProductStep):
        if step.product_type is not None:
            return None
        return SemanticReference(semantic_type="data_product")
    if isinstance(step, RetrieveCutoutStep):
        return None
    return None


def event_material_capabilities(
    step: EnrichStep, earlier_steps: tuple[Step, ...], graph: CapabilityGraph,
) -> tuple[PopulationMaterialCapability, ...]:
    """Resolve an event fetch against the route that owns its candidate set."""
    from .ir.predicates import ExistsPredicate

    if step.target is not None or not retrieval_sources(step):
        return ()
    if step.op == "get_summary":
        requirement = SemanticReference(semantic_type="summary")
    elif isinstance(step, (RetrieveMeasurementStep, RetrieveClassificationStep, RetrieveDataProductStep)):
        requirement = retrieval_record_requirement(step)
    else:
        return ()
    if requirement is None or endpoint_time_context(step) is not None:
        return ()

    for index in range(len(earlier_steps) - 1, -1, -1):
        owner = earlier_steps[index]
        if isinstance(owner, RetrievePopulationStep):
            break
        if isinstance(owner, MatchStep) or isinstance(owner, EnrichStep) and owner.target is not None:
            return ()
    else:
        return ()
    if owner.entity != "event" and (owner.target is None or owner.target.kind != "event"):
        return ()

    delivered = validate_step_capabilities(owner, graph)
    if delivered.status != "supported":
        return ()
    material = []
    for source in retrieval_sources(step):
        exact = [item for item in delivered.source_results if item.source is not None
                 and item.source.broker == source.broker and item.source.origin == source.origin]
        if len(exact) != 1 or len(exact[0].candidates) != 1:
            return ()
        item, = exact
        endpoint, = item.candidates
        requested = and_predicates(ExistsPredicate(reference=ref) for ref in step.required_components)
        variants = required_material_variants(item, graph, discovery_only=True)
        types = []
        for fields in variants:
            if requested is not None and predicate_material_gaps(requested, fields, broker=endpoint.broker):
                return ()
            types.append({field.semantic_record_type for field in fields
                          if semantic_record_noun_matches(field.semantic_record_type, requirement.semantic_type)
                          and (requirement.producer is None or
                               _semantic_record_producer(field.semantic_record_type) == requirement.producer)})
        common = set.intersection(*types)
        if not common:
            return ()
        material.append(PopulationMaterialCapability(index, source, endpoint, tuple(sorted(common))))
    return tuple(material)


def classification_material_capabilities(
    step: RetrieveClassificationStep, earlier_steps: tuple[Step, ...],
    graph: CapabilityGraph,
) -> tuple[PopulationMaterialCapability, ...]:
    """Prove discovery material without selecting endpoints or building plans.

    This is the narrow dynamic-classifier reuse contract. Fresh retrieval support
    still comes from validate_step_capabilities. Empty evidence means this proof
    cannot establish an owner for every requested source.
    """
    from .ir.predicates import ExistsPredicate

    if step.target is not None or step.classifier is None or not retrieval_sources(step):
        return ()
    owner_index = None
    for index in range(len(earlier_steps) - 1, -1, -1):
        previous = earlier_steps[index]
        if isinstance(previous, RetrievePopulationStep):
            owner_index = index
            break
        if isinstance(previous, DeriveStep):
            continue
        if isinstance(previous, EnrichStep) and retrieval_record_requirement(previous) is not None:
            continue
        return ()
    if owner_index is None:
        return ()
    owner = earlier_steps[owner_index]
    requirement = retrieval_record_requirement(step)
    if (
        not is_search(owner)
        or owner.recency is not None and (
            owner.recency.after is None or owner.recency.after < len(earlier_steps)
        )
        or requirement is None or not predicate_requires_reference(owner.condition, requirement)
    ):
        return ()
    discovery = validate_step_capabilities(owner, graph)
    if discovery.status != "supported":
        return ()

    material = []
    for source in retrieval_sources(step):
        if source.broker is None or source.origin is None:
            return ()
        exact = []
        for result in discovery.source_results:
            if result.source != source or len(result.candidates) != 1:
                continue
            endpoint, = result.candidates
            variants = required_material_variants(result, graph, discovery_only=True)
            requested = and_predicates(ExistsPredicate(reference=ref) for ref in step.required_components)
            proved = tuple({
                field.semantic_record_type for field in fields
                if semantic_record_noun_matches(field.semantic_record_type, "classification")
                and (producer := _semantic_record_producer(field.semantic_record_type)) is not None
                and (producer == requirement.producer or _DYNAMIC_QUALIFIER.fullmatch(producer))
            } for fields in variants if requested is None
                or not predicate_material_gaps(requested, fields, broker=source.broker))
            common = set.intersection(*proved) if proved and len(proved) == len(variants) else set()
            if common:
                exact.append(PopulationMaterialCapability(owner_index, source, endpoint, tuple(sorted(common))))
        # Discovery-only classifiers can expose a fixed producer on a native
        # route without a separate ID-targeted classification recipe.
        discovery_only = len(exact) == 1 and all(
            _semantic_record_producer(product) == requirement.producer for product in exact[0].record_types
        ) and validate_step_capabilities(
            step.model_copy(update={"sources": [source]}), graph,
        ).status != "supported"
        if step.required_components or discovery_only:
            if len(exact) != 1:
                return ()
            material.extend(exact)
            continue
        retrieval = validate_step_capabilities(
            step.model_copy(update={"classifier": None, "sources": [source]}), graph,
        )
        if (
            retrieval.status != "supported" or len(retrieval.source_results) != 1
            or len(retrieval.source_results[0].candidates) != 1
            or len(retrieval.source_results[0].recipes) != 1
        ):
            return ()
        recipe, = retrieval.source_results[0].recipes
        # A fresh retrieval can compose several targeted classifier calls.
        # Their producer selectors do not invalidate already-proven, qualified
        # discovery material. Other constants (class, score, page limits, etc.)
        # still require fresh execution; they are not merely producer selection.
        for call in recipe.calls:
            selectors = tuple(
                binding for binding in graph.request_constraints_for(
                    recipe.broker, recipe.origin, call.endpoint,
                )
                if binding.semantic_path == "classification.provenance.producer.name"
                and binding.operator == "="
            )
            if not all(
                isinstance(parameter.source, StepValueSource)
                and parameter.source.path in {("target", "ids"), ("classifier",)}
                or isinstance(parameter.source, ConstantValueSource)
                and isinstance(parameter.source.value, str)
                and any(
                    binding.parameter == parameter.parameter
                    and (binding.values is None or parameter.source.value in binding.values)
                    for binding in selectors
                )
                for parameter in call.params
            ):
                return ()
        matches = []
        for result in discovery.source_results:
            # Multiple alternatives supply no uniquely established execution.
            if len(result.candidates) != 1 or len(result.recipes) > 1:
                continue
            if result.recipes:
                recipe, = result.recipes
                if (recipe.broker, recipe.origin) != (source.broker, source.origin):
                    continue
                calls = tuple(
                    (call.endpoint, tuple(output.semantic_record_type for output in call.outputs))
                    for call in recipe.calls
                    if call.required and not any(
                        isinstance(parameter.source, (CallValueSource, ConstantValueSource))
                        for parameter in call.params
                    )
                )
            else:
                endpoint, = result.candidates
                if (endpoint.broker, endpoint.origin) != (source.broker, source.origin):
                    continue
                calls = ((endpoint.endpoint, tuple(
                    record.semantic_record_type for record in graph.records_for_endpoint(
                        endpoint.broker, endpoint.origin, endpoint.endpoint,
                    )
                )),)
            for endpoint_name, outputs in calls:
                records = tuple(dict.fromkeys(
                    record for record in outputs
                    if semantic_record_noun_matches(record, "classification")
                    and (producer := _semantic_record_producer(record)) is not None
                    and _DYNAMIC_QUALIFIER.fullmatch(producer)
                ))
                if not records:
                    continue
                endpoint = next(item for item in graph.endpoints_for(source.broker, source.origin)
                                if item.endpoint == endpoint_name)
                matches.append(PopulationMaterialCapability(owner_index, source, endpoint, records))
        if len(matches) != 1:
            return ()
        material.extend(matches)
    return tuple(material)


def collection_workflow_issues(
    workflow: WorkflowIR, graph: CapabilityGraph,
) -> tuple[tuple[int, str], ...]:
    """Prove collection inputs from required material before their occurrence.

    A source group consists of alternative feasible routes. A reference must be
    supplied by every route in at least one earlier required source group. Groups
    from independent required calls/Steps can jointly supply different references.
    This proves mapped material availability, never collection completeness,
    observed values, delivered bands, or success of an optional call.
    """
    from .ir.predicates import contains_container_reference, contains_collection_predicate
    from .ir.models import LIGHTCURVE_DERIVATION_METHOD
    lightcurve_material = False
    for index, step in enumerate(workflow.steps):
        if isinstance(step, RetrievePopulationStep) or isinstance(step, EnrichStep) and step.target is not None:
            lightcurve_material = False
        if isinstance(step, RetrieveLightcurveStep):
            lightcurve_material = True
        if isinstance(step, DeriveLightcurveStep):
            if not lightcurve_material:
                return ((index, f"{LIGHTCURVE_DERIVATION_METHOD} requires a lightcurve evidence retrieval before derivation"),)
            if step.target is not None or retrieval_sources(step) or step.bands is not None:
                return ((index, f"{LIGHTCURVE_DERIVATION_METHOD} uses earlier broker lightcurves without extra target, source or band selection"),)
    targets = tuple(index for index, step in enumerate(workflow.steps)
                    if contains_collection_predicate(workflow.local_retrieval_condition(index)) or
                    (not isinstance(step, ConfirmStep) and contains_container_reference(workflow.local_retrieval_condition(index))))
    if not targets:
        return ()
    forbidden = tuple((index, "collection predicates in confirm are not admitted (item 6)")
                      for index in targets if isinstance(workflow.steps[index], ConfirmStep))
    if forbidden:
        return forbidden
    for owner_index, step in enumerate(workflow.steps):
        if is_search(step) and step.recency is not None:
            boundary = step.recency.after
            if contains_collection_predicate(workflow.local_retrieval_condition(owner_index)):
                owner = boundary if boundary in targets else owner_index
                return ((owner, "item 4a: initial collection predicates with latest require complete selection scheduling"),)

    # Each group is a tuple of alternative required output sets. Empty variants
    # are retained: a projection or route without a field is not a proof.
    groups = []
    local_products = set()
    native_lightcurves = set()
    origins = ()
    issues = []

    def gaps(predicate, material, candidate_origins):
        labels = set(predicate_material_gaps(predicate, (), broker=""))
        missing = []
        for origin in candidate_origins or (None,):
            absent = set(labels)
            for reference in iter_semantic_references(predicate):
                if reference.channel not in (None, "alertissimo"):
                    continue
                root = reference.field_path.split(".")[0]
                if any(reference.semantic_type == noun and origin in (None, survey)
                       and reference.producer in (None, method) and (not root or root in arrays)
                       for noun, method, _, survey, arrays in local_products):
                    absent.discard(reference.qualified_record_type + ("." + reference.field_path if reference.field_path else ""))
            for variants in material:
                applicable = tuple(tuple(field for field in fields if origin in (None, field.origin))
                                   for fields in variants
                                   if not fields or origin is None or any(field.origin == origin for field in fields))
                if applicable:
                    route_gaps = {gap for fields in applicable
                                  for gap in predicate_material_gaps(predicate, fields, broker="")}
                    absent.intersection_update(route_gaps)
            missing.extend(f"{origin or 'unresolved origin'}: {label}" for label in sorted(absent))
        return tuple(missing)

    for index, step in enumerate(workflow.steps[:max(targets) + 1]):
        predicate = workflow.local_retrieval_condition(index)
        collection = index in targets
        if isinstance(step, RetrievePopulationStep) or isinstance(step, EnrichStep) and step.target is not None:
            groups = []
            local_products.clear()
            native_lightcurves.clear()
            origins = tuple(dict.fromkeys(source.origin for source in retrieval_sources(step) if source.origin))
        if isinstance(step, RetrieveLightcurveStep):
            native_lightcurves.update((source.origin or origin, source.broker) for source in retrieval_sources(step)
                                      for origin in (origins or (None,)))
        if isinstance(step, DeriveLightcurveStep):
            arrays = (frozenset({"points", "forced_photometry_points"}) if step.method == "composite"
                      else LIGHTCURVE_DERIVATION_ARRAYS)
            local_products.update(("lightcurve", step.method, "alertissimo", survey, arrays)
                                  for survey, _ in native_lightcurves)
        if isinstance(step, (DeriveColorColorStep, DeriveColorMagnitudeStep)):
            noun = "color_color" if isinstance(step, DeriveColorColorStep) else "color_magnitude"
            local_products.update((noun, "nearest_v1", "alertissimo", survey, frozenset({"points"}))
                                  for survey, _ in native_lightcurves)
        if isinstance(step, RetrieveClassificationStep) and step.classifier is not None:
            def keep(field):
                affected = not retrieval_sources(step) or any(
                    source.broker in (None, field.broker) and source.origin in (None, field.origin)
                    for source in retrieval_sources(step))
                producer = _semantic_record_producer(field.semantic_record_type)
                return (not affected or not semantic_record_noun_matches(field.semantic_record_type, "classification")
                        or producer == step.classifier or bool(_DYNAMIC_QUALIFIER.fullmatch(producer or "")))
            groups = [tuple(tuple(field for field in fields if keep(field)) for fields in variants)
                      for variants in groups]
        else:
            keep = lambda field: True

        available = []
        if isinstance(step, (RetrievePopulationStep, EnrichStep)) and not is_sql_search(step):
            projected = population_routes(workflow, index, graph) if isinstance(step, RetrievePopulationStep) else ()
            if projected:
                source_results = tuple(source for _, source in projected)
            else:
                candidates = initial_discovery_steps(workflow, graph) if index == 0 else None
                source_results = tuple(source for candidate in (candidates or (step,))
                                       for source in validate_step_capabilities(candidate, graph).source_results)
            for source in source_results:
                if source.status != "supported":
                    continue
                variants = required_material_variants(source, graph)
                available.append(tuple(tuple(field for field in fields if keep(field)) for fields in variants))
            if collection and is_search(step):
                # A discovery residual runs before supplementary retrievals.
                discovery = tuple(required_material_variants(source, graph, discovery_only=True)
                                  for source in source_results if source.status == "supported")
                missing = gaps(predicate, discovery, origins)
                if missing:
                    issues.append((index, "item 4a: initial collection predicate lacks guaranteed discovery-call material: "
                                   + repr(missing)))
            groups.extend(available)
            if collection and (isinstance(step, EnrichStep) or is_lookup(step)):
                missing = gaps(predicate, groups, origins)
                if missing:
                    issues.append((index, "item 4a: collection filter requires material guaranteed at this step: "
                                   + repr(missing)))
        elif collection and isinstance(step, PruneStep):
            missing = gaps(predicate, groups, origins)
            if missing:
                issues.append((index, "item 4a: collection filter requires material guaranteed before this step: "
                               + repr(missing)))
        elif collection:
            issues.append((index, "item 4a: collection predicate has no admitted material evaluation placement"))
        if collection:
            from alertissimo.data_layer.runtime.capability_graph import declared_collection_products
            from .ir.predicates import validate_collection_selectors
            fields = tuple(dict.fromkeys(field for variants in groups for variant in variants for field in variant))
            products = declared_collection_products(fields) + tuple(sorted(local_products, key=lambda item: item[:4]))
            try:
                validate_collection_selectors(predicate, products)
            except ValueError as error:
                issues.append((index, str(error)))
    return tuple(issues)


def confirmation_voice_issues(
    workflow: WorkflowIR, graph: CapabilityGraph, *, start_index: int = 0,
) -> tuple[tuple[int, str], ...]:
    """Validate voices against candidate surveys, not a producer-inferred origin."""
    origins = None
    issues = []
    for index, step in enumerate(workflow.steps):
        if isinstance(step, RetrievePopulationStep):
            known = tuple(dict.fromkeys(source.origin for source in retrieval_sources(step) if source.origin is not None))
            origins = known or None
        if index >= start_index and isinstance(step, ConfirmStep):
            error = classifier_voice_error(retrieval_sources(step), graph, candidate_origins=origins)
            if error is not None:
                issues.append((index, error))
    return tuple(issues)


def validate_workflow_capabilities(
    workflow: WorkflowIR, graph: CapabilityGraph
) -> tuple[CapabilityValidationResult, ...]:
    voice_issues = dict(confirmation_voice_issues(workflow, graph))
    issues = dict(collection_workflow_issues(workflow, graph))
    return tuple(
        CapabilityValidationResult(step.op, getattr(step, "semantic_type", None), "unsupported", (), voice_issues[index])
        if index in voice_issues else
        CapabilityValidationResult(step.op, getattr(step, "semantic_type", None), "deferred", (), issues[index])
        if index in issues else validate_step_capabilities(step, graph)
        for index, step in enumerate(workflow.steps)
    )


__all__ = [
    "CapabilityValidationResult",
    "PopulationMaterialCapability",
    "SourceCapabilityResult",
    "ValidationStatus",
    "candidate_capabilities",
    "classification_material_capabilities",
    "collection_workflow_issues",
    "required_material_variants",
    "retrieval_record_requirement",
    "validate_step_capabilities",
    "validate_workflow_capabilities",
    "confirmation_voice_issues",
]
