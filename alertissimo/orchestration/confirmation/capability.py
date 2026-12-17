"""Provider-independent endpoint eligibility for confirmation."""

from __future__ import annotations

import re

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    semantic_record_noun_matches,
)
from alertissimo.orchestration.ir.predicates import (
    BooleanPredicate, ComparisonPredicate, Predicate, PredicateLiteral,
    SemanticReference, iter_semantic_references,
)


def reviewed_classifier_voice(broker, origin, producer) -> bool:
    """Availability belongs to this classifier and survey, never an origin alias."""
    from alertissimo.data_layer.runtime import classification_headline as policy

    if origin is None or not (policy.PROVIDERS_ROOT / broker / origin / "classifiers.yaml").is_file():
        return False
    inventory = policy.load_policy(broker, origin)
    return any(method["producer"] == producer and method["kind"] != "score_only" and any(
        row["status"] == "candidate" and bool(row.get("codes")) for row in method["vocabulary"]
    ) for method in inventory["classifiers"])


def classifier_voice_error(sources, graph, *, candidate_origins=None) -> str | None:
    """Each explicit classifier must be reviewed in at least one candidate survey."""
    from alertissimo.data_layer.runtime import classification_headline as policy

    groups = {(source.broker, source.producer) for source in sources if source.producer is not None}
    for broker, producer in sorted(groups):
        selected = [source for source in sources if (source.broker, source.producer) == (broker, producer)]
        origins = {source.origin for source in selected if source.origin is not None}
        if any(source.origin is None for source in selected):
            origins.update(candidate_origins if candidate_origins is not None else (
                endpoint.origin for endpoint in graph.query_endpoints(broker=broker)))
        if candidate_origins is not None:
            origins.intersection_update(candidate_origins)
        if any(reviewed_classifier_voice(broker, origin, producer) for origin in origins):
            continue
        found = any(
            any(method["producer"] == producer for method in policy.load_policy(broker, origin)["classifiers"])
            for origin in origins
            if (policy.PROVIDERS_ROOT / broker / origin / "classifiers.yaml").is_file()
        )
        if not found:
            return f"{broker} has no classifier named {producer} (voice {producer}:{broker})"
        return f"voice {producer}:{broker} has no reviewed candidate rows in the candidate surveys"
    return None


def voice_predicate(predicate, source):
    """Bind a classifier voice's unqualified assessment to its own native record.

    Explicit foreign qualifiers retain their meaning and cannot borrow another
    classifier's assertion. The available-status conjunct shares the classifier
    witness with its condition, so unreviewed versions cannot supply a vote.
    Bare broker sources preserve their existing predicate unchanged.
    """
    if source.producer is None:
        return predicate

    def bind(node):
        if isinstance(node, SemanticReference):
            if node.semantic_type == "classification" and node.producer in (None, "headline", source.producer):
                return node.model_copy(update={
                    "producer": source.producer, "channel": node.channel or source.broker,
                })
        elif getattr(node, "kind", None) == "comparison":
            return node.model_copy(update={"left": bind(node.left), "right": bind(node.right)})
        elif getattr(node, "kind", None) == "boolean":
            return node.model_copy(update={"operands": tuple(bind(item) for item in node.operands)})
        elif getattr(node, "kind", None) == "exists":
            return node.model_copy(update={"reference": bind(node.reference)})
        elif getattr(node, "kind", None) == "not":
            return node.model_copy(update={"operand": bind(node.operand)})
        return node

    available = ComparisonPredicate(
        left=SemanticReference(semantic_type="classification", producer=source.producer,
                               channel=source.broker, field_path="best.status"),
        operator="=", right=PredicateLiteral(value="available"),
    )
    return available if predicate is None else BooleanPredicate(
        operator="and", operands=(available, bind(predicate)),
    )


_HISTORY_OPERATIONS = frozenset({"lightcurve", "lightcurve_lookup"})
_DYNAMIC_QUALIFIER = re.compile(r"^\{[^{}]+\}$")


def _prefer_collection(
    endpoints: tuple[EndpointCapability, ...],
) -> tuple[EndpointCapability, ...]:
    """Prefer batch confirmation, while retaining singular-only provider support."""

    collection = tuple(
        endpoint
        for endpoint in endpoints
        if "target_id" in endpoint.collection_binding_roles
    )
    return collection or endpoints


def _emits_object_evidence(
    graph: CapabilityGraph,
    endpoint: EndpointCapability,
) -> bool:
    return any(
        semantic_record_noun_matches(mapping.semantic_record_type, noun)
        and mapping.relative_field_path == "identity.object_id"
        for mapping in graph.fields_for_endpoint(
            endpoint.broker, endpoint.origin, endpoint.endpoint
        )
        for noun in ("summary", "measurement")
    )


def _record_parts(semantic_type: str) -> tuple[str, str | None, str | None]:
    noun, at, qualifiers = semantic_type.partition("@")
    if not at:
        return noun, None, None
    producer, colon, channel = qualifiers.partition(":")
    return noun, producer or None, (channel or None) if colon else None


def _qualifier_matches(actual: str | None, requested: str | None) -> bool:
    if requested is None:
        return True
    if actual is None:
        return False
    return actual.lower() == requested.lower() or bool(_DYNAMIC_QUALIFIER.fullmatch(actual))


def _emits_reference(
    graph: CapabilityGraph,
    endpoint: EndpointCapability,
    *,
    noun: str,
    field_path: str,
    producer: str | None,
    channel: str | None,
) -> bool:
    for mapping in graph.fields_for_endpoint(
        endpoint.broker, endpoint.origin, endpoint.endpoint
    ):
        actual_noun, actual_producer, actual_channel = _record_parts(
            mapping.semantic_record_type
        )
        # Legacy fixed-producer records omit the channel suffix. Their channel
        # still belongs to this field's provider, as in normalized evaluation.
        actual_channel = actual_channel or mapping.broker
        if actual_noun != noun:
            continue
        if field_path and field_path != mapping.relative_field_path:
            continue
        if not _qualifier_matches(actual_producer, producer):
            continue
        if not _qualifier_matches(actual_channel, channel):
            continue
        return True
    return False


def _emits_predicate_evidence(
    graph: CapabilityGraph,
    endpoint: EndpointCapability,
    predicate: Predicate,
) -> bool:
    """Return whether one endpoint can materialize every predicate record selector."""

    references = tuple(iter_semantic_references(predicate))
    return bool(references) and all(
        _emits_reference(
            graph,
            endpoint,
            noun=reference.semantic_type,
            field_path=reference.field_path,
            producer=reference.producer,
            channel=reference.channel,
        )
        for reference in references
    )


def confirmation_endpoints(
    graph: CapabilityGraph,
    *,
    broker: str | None,
    origin: str | None,
    predicate: Predicate | None = None,
    candidates: tuple[EndpointCapability, ...] | None = None,
    lookup_endpoints: frozenset[tuple[str, str, str]] | None = None,
    history_endpoints: frozenset[tuple[str, str, str]] | None = None,
) -> tuple[EndpointCapability, ...]:
    """Return the best registered target-bound evidence endpoints for one source.

    Bare confirmation asks only whether the exact candidate exists, so it prefers
    explicit object lookups and otherwise accepts target-bound history/object
    evidence. Predicate confirmation is stricter: a participating endpoint must be
    able to materialize every semantic field referenced by the canonical predicate.
    Missing predicate capability is therefore not interpreted as a negative vote.

    The tiers are semantic/provider-contract driven; no broker or endpoint name is
    special-cased here.
    """

    # Recipe resolution supplies validated candidates and registry-derived tiers.
    # Callers for unmigrated providers retain the legacy tag-based tiers.
    bindable = tuple(
        endpoint
        for endpoint in (candidates if candidates is not None else graph.query_endpoints(broker=broker, origin=origin))
        if "target_id" in endpoint.binding_roles
    )
    def in_tier(endpoint, declared, operations):
        return (
            (endpoint.broker, endpoint.origin, endpoint.endpoint) in declared
            if declared is not None else bool(operations.intersection(endpoint.operation_types))
        )

    if predicate is not None:
        compatible = tuple(
            endpoint
            for endpoint in bindable
            if _emits_object_evidence(graph, endpoint)
            and _emits_predicate_evidence(graph, endpoint, predicate)
        )
        object_lookup = tuple(
            endpoint
            for endpoint in compatible
            if in_tier(endpoint, lookup_endpoints, {"object_lookup"})
        )
        return _prefer_collection(object_lookup or compatible)

    object_lookup = tuple(
        endpoint
        for endpoint in bindable
        if in_tier(endpoint, lookup_endpoints, {"object_lookup"})
        and _emits_object_evidence(graph, endpoint)
    )
    if object_lookup:
        return _prefer_collection(object_lookup)

    history = tuple(
        endpoint
        for endpoint in bindable
        if in_tier(endpoint, history_endpoints, _HISTORY_OPERATIONS)
        and _emits_object_evidence(graph, endpoint)
    )
    if history:
        return _prefer_collection(history)

    return _prefer_collection(
        tuple(
            endpoint for endpoint in bindable if _emits_object_evidence(graph, endpoint)
        )
    )


__all__ = ["confirmation_endpoints", "classifier_voice_error", "reviewed_classifier_voice", "voice_predicate"]
