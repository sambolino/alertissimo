"""Partition semantic predicates into endpoint pushdown and residual pruning."""

from __future__ import annotations

from typing import Any

from alertissimo.data_layer.runtime.capability_graph import (
    CapabilityGraph,
    EndpointCapability,
    RequestConstraintCapability,
    canonical_semantic_path,
)
from alertissimo.data_layer.runtime.classification_headline import (
    classification_derived_reference, classifier_label_is_exclusive,
)
from alertissimo.data_layer.transforms.sql import enum_comparison, numeric_comparison
from alertissimo.data_layer.runtime.recipes import SqlJoinCapability
from alertissimo.data_layer.transforms.elasticsearch import (
    conjoin as conjoin_elasticsearch,
    numeric_comparison as elasticsearch_numeric_comparison,
)
from alertissimo.orchestration.ir.predicates import (
    BooleanPredicate,
    ComparisonPredicate,
    ExistsPredicate,
    Predicate,
    PredicateLiteral,
    SemanticReference,
    and_predicates,
    iter_semantic_references,
)
from alertissimo.orchestration.runtime.models import PredicateRealization


_INVERT_OPERATOR = {
    "=": "=",
    "!=": "!=",
    "<": ">",
    "<=": ">=",
    ">": "<",
    ">=": "<=",
}


def _constraint_lookup(
    graph: CapabilityGraph, endpoint: EndpointCapability,
    constraints: tuple[RequestConstraintCapability, ...] | None,
) -> dict[tuple[str, str], tuple[RequestConstraintCapability, ...]]:
    grouped: dict[tuple[str, str], list[RequestConstraintCapability]] = {}
    available = constraints if constraints is not None else graph.request_constraints_for(
        endpoint.broker, endpoint.origin, endpoint.endpoint
    )
    for item in available:
        if (item.broker, item.origin, item.endpoint) != (endpoint.broker, endpoint.origin, endpoint.endpoint):
            continue
        grouped.setdefault((canonical_semantic_path(item.semantic_path), item.operator), []).append(item)
    return {key: tuple(values) for key, values in grouped.items()}


def _comparison_parts(
    predicate: ComparisonPredicate,
) -> tuple[SemanticReference, str, Any] | None:
    # Resolved taxonomy sets are local semantics, even if a provider happens
    # to declare a binding for the same path in future.
    if any(isinstance(value, PredicateLiteral) and isinstance(value.value, tuple)
           for value in (predicate.left, predicate.right)):
        return None
    if isinstance(predicate.left, SemanticReference) and isinstance(
        predicate.right, PredicateLiteral
    ):
        return predicate.left, predicate.operator, predicate.right.value
    if isinstance(predicate.left, PredicateLiteral) and isinstance(
        predicate.right, SemanticReference
    ):
        return (
            predicate.right,
            _INVERT_OPERATOR[predicate.operator],
            predicate.left.value,
        )
    return None


def _field_constraint(reference, operator, value, *, lookup, endpoint, graph):
    """Respect an authored producer; unqualified equality needs exclusivity."""
    matches = []
    for binding in lookup.get((reference.ontology_path, operator), ()):
        record = binding.semantic_path.partition(".")[0]
        _, at, qualifier = record.partition("@")
        if not at:
            matches.append(binding)
            continue
        producer, _, channel = qualifier.partition(":")
        if reference.channel not in (None, channel or endpoint.broker):
            continue
        if reference.producer is not None:
            if reference.producer == producer:
                matches.append(binding)
            continue
        # The whole pair matters, including producers delivered by other routes.
        producers = {
            field.semantic_record_type.partition("@")[2].partition(":")[0]
            for field in graph.field_mapping_capabilities
            if (field.broker, field.origin) == (endpoint.broker, endpoint.origin)
            and canonical_semantic_path(field.semantic_path) == reference.ontology_path
        }
        others = producers - {producer}
        if not others or (
            reference.ontology_path == "classification.best.class" and operator == "="
            and classifier_label_is_exclusive(endpoint.broker, endpoint.origin, producer, value, others)
        ):
            matches.append(binding)
    # A producer-specific declaration owns its physical contract; a generic
    # binding remains the fallback for the other producers. Never combine them.
    specific = [item for item in matches if "@" in item.semantic_path]
    matches = specific or matches
    return matches[0] if len(matches) == 1 else None


def _producer_constraint(reference, binding, *, lookup, endpoint, graph):
    producer = reference.producer or binding.semantic_path.partition("@")[2].partition(".")[0].partition(":")[0]
    if not producer:
        return None, None
    selector = reference.model_copy(update={"field_path": "provenance.producer.name", "producer": producer})
    constraint = _field_constraint(selector, "=", producer, lookup=lookup, endpoint=endpoint, graph=graph)
    if ("@" in binding.semantic_path and constraint is not None
        and any(item.parameter == constraint.parameter for item in binding.params)):
        # An explicit physical selector constant may encode a case-sensitive
        # native name. Otherwise keep the independently declared selector.
        return producer, None
    return producer, constraint


def _constant_parameter_names(predicate, lookup, *, endpoint, graph):
    """Find constants on bindings actually used by a successful realization."""
    if isinstance(predicate, BooleanPredicate):
        return set().union(*(_constant_parameter_names(part, lookup, endpoint=endpoint, graph=graph)
                             for part in predicate.operands))
    parts = _comparison_parts(predicate) if isinstance(predicate, ComparisonPredicate) else None
    if parts is None:
        return set()
    reference, operator, value = parts
    binding = _field_constraint(reference, operator, value, lookup=lookup, endpoint=endpoint, graph=graph)
    bindings = [binding] if binding is not None else []
    if binding is not None:
        _, selector = _producer_constraint(reference, binding, lookup=lookup, endpoint=endpoint, graph=graph)
        if selector is not None:
            bindings.append(selector)
    return {assignment.parameter for binding in bindings for assignment in binding.params}


def _parameter_conflict(name, endpoint):
    # Imported lazily: the planner also imports this predicate realizer.
    from .planner import PlanningError
    raise PlanningError(f"conflicting planned parameter {name!r} for "
                        f"{endpoint.broker}/{endpoint.origin}/{endpoint.endpoint}")


def _atomic_pushdown(
    predicate: Predicate,
    *,
    endpoint: EndpointCapability,
    graph: CapabilityGraph,
    lookup: dict[tuple[str, str], tuple[RequestConstraintCapability, ...]],
) -> PredicateRealization:
    if not isinstance(predicate, ComparisonPredicate):
        return PredicateRealization(residual=predicate)

    parts = _comparison_parts(predicate)
    if parts is None:
        return PredicateRealization(residual=predicate)
    reference, operator, value = parts
    if classification_derived_reference(reference):
        return PredicateRealization(residual=predicate)

    if reference.channel is not None and reference.channel != endpoint.broker:
        return PredicateRealization(residual=predicate)

    field_constraint = _field_constraint(
        reference, operator, value, lookup=lookup, endpoint=endpoint, graph=graph,
    )
    if field_constraint is None:
        return PredicateRealization(residual=predicate)
    if field_constraint.values is not None and not any(
        type(value) is type(allowed) and value == allowed
        for allowed in field_constraint.values
    ):
        return PredicateRealization(residual=predicate)

    if field_constraint.parameter is None:
        return PredicateRealization(pushdown=predicate, residual=predicate)

    params: dict[str, Any] = {field_constraint.parameter: value}

    # A qualified producer is part of the semantic reference. Pushdown is safe
    # with an authored binding qualifier, a server selector, or one fixed
    # producer for this mapped leaf. Mixed/dynamic output alone proves nothing.
    producer, producer_constraint = _producer_constraint(
        reference, field_constraint, lookup=lookup, endpoint=endpoint, graph=graph)
    if producer is not None:
        if producer_constraint is None and "@" not in field_constraint.semantic_path:
            record_types = {
                field.semantic_record_type
                for field in graph.fields_for_endpoint(endpoint.broker, endpoint.origin, endpoint.endpoint)
                if canonical_semantic_path(field.semantic_path) == reference.ontology_path
            }
            if not record_types or any(
                record.partition("@")[2].partition(":")[0] != producer
                or reference.channel is not None and (
                    record.partition(":")[2] or endpoint.broker
                ) != reference.channel
                for record in record_types
            ):
                return PredicateRealization(residual=predicate)
        elif producer_constraint is not None and producer_constraint.parameter is not None:
            existing = params.get(producer_constraint.parameter)
            if existing is not None and existing != producer:
                return PredicateRealization(residual=predicate)
            if producer_constraint.values is not None and producer not in producer_constraint.values:
                return PredicateRealization(residual=predicate)
            params[producer_constraint.parameter] = producer

    from collections.abc import Mapping
    def physical(value):
        if isinstance(value, Mapping):
            return {key: physical(item) for key, item in value.items()}
        if isinstance(value, tuple):
            return [physical(item) for item in value]
        return value

    for binding in (field_constraint, producer_constraint):
        for assignment in binding.params if binding is not None else ():
            constant = physical(assignment.source.value)
            if assignment.parameter in params and params[assignment.parameter] != constant:
                _parameter_conflict(assignment.parameter, endpoint)
            params[assignment.parameter] = constant

    exact = field_constraint.exact and (
        producer_constraint is None or producer_constraint.exact
    )
    if field_constraint.sql_column is not None:
        try:
            params[field_constraint.parameter] = (
                enum_comparison(field_constraint.sql_column, operator, value, values=field_constraint.values)
                if field_constraint.values is not None else numeric_comparison(
                    field_constraint.sql_column, operator, value, subtract=field_constraint.sql_subtract,
                )
            )
        except (ValueError, OverflowError):
            return PredicateRealization(residual=predicate)
    if field_constraint.elasticsearch_field is not None:
        try:
            params[field_constraint.parameter] = elasticsearch_numeric_comparison(
                field_constraint.elasticsearch_field, operator, value,
                identity_field=field_constraint.elasticsearch_identity,
            )
        except (ValueError, OverflowError):
            return PredicateRealization(residual=predicate)
    return PredicateRealization(
        pushdown=predicate, params=params, residual=None if exact else predicate,
    )


def _realize_predicate(
    predicate: Predicate,
    *,
    endpoint: EndpointCapability,
    graph: CapabilityGraph,
    constraints: tuple[RequestConstraintCapability, ...] | None = None,
) -> PredicateRealization:
    """Partition one semantic predicate for one already-selected endpoint.

    The result never changes the predicate's meaning. Unsupported parts remain
    residual and can be evaluated after normalization. Partial pushdown is only
    performed across conjunctions, where executing a supported subset produces
    a safe superset for residual pruning.

    An explicit constraints tuple restricts realization to that call's compiled
    bindings. An empty tuple disables pushdown; None retains endpoint lookup for
    the legacy single-call planner and direct inspection callers.

    A binding may restrict its typed literal values. Non-exact selectors supply
    candidate supersets and retain the same predicate for normalized rechecking.
    """

    lookup = _constraint_lookup(graph, endpoint, constraints)

    if not isinstance(predicate, BooleanPredicate) or predicate.operator != "and":
        return _atomic_pushdown(predicate, endpoint=endpoint, graph=graph, lookup=lookup)

    pushdown_parts: list[Predicate] = []
    residual_parts: list[Predicate] = []
    params: dict[str, Any] = {}
    constant_names = set()

    for operand in predicate.operands:
        realization = _realize_predicate(
            operand, endpoint=endpoint, graph=graph, constraints=constraints,
        )
        constant_names.update(_constant_parameter_names(realization.pushdown, lookup, endpoint=endpoint, graph=graph))
        for name, value in realization.params.items():
            if name in params and params[name] != value:
                if name in constant_names:
                    _parameter_conflict(name, endpoint)
                if any(item.parameter == name and item.elasticsearch_field is not None
                       for matches in lookup.values() for item in matches):
                    params[name] = conjoin_elasticsearch(params[name], value)
                    continue
                if any(item.parameter == name and item.sql_column is not None
                       for matches in lookup.values() for item in matches):
                    # SQL conditions form a conjunction; range bounds do not
                    # compete for one scalar request value.
                    params[name] = f"({params[name]}) AND ({value})"
                    continue
                # Combining incompatible physical values would require parameter-
                # specific algebra. Keep the whole semantic predicate residual.
                return PredicateRealization(residual=predicate)
            params[name] = value
        if realization.pushdown is not None:
            pushdown_parts.append(realization.pushdown)
        if realization.residual is not None:
            residual_parts.append(realization.residual)

    return PredicateRealization(
        pushdown=and_predicates(pushdown_parts),
        residual=and_predicates(residual_parts),
        params=params,
    )


def discovery_predicate_variants(predicate):
    """Distribute a finite native union into complete conjunctive requests.

    Each branch retains its own assertion-local residual. No unsupported OR arm
    can disappear into a broad scan; callers must prove every branch's pushdown.
    """
    if isinstance(predicate, BooleanPredicate):
        if predicate.operator == "or":
            branches = tuple(branch for operand in predicate.operands
                             for branch in discovery_predicate_variants(operand))
            # This slice realizes finite, explicitly qualified native class
            # unions. Other OR predicates keep their existing residual behavior.
            parts = tuple(_comparison_parts(branch) if isinstance(branch, ComparisonPredicate) else None
                          for branch in branches)
            if not all(part is not None and part[0].semantic_type == "classification"
                       and part[0].field_path == "best.class" and part[0].producer is not None
                       and part[0].channel is not None and part[1] == "=" for part in parts):
                return (predicate,)
            return tuple(dict.fromkeys(branches))
        combinations = ((),)
        for operand in predicate.operands:
            combinations = tuple((*prefix, branch) for prefix in combinations
                                 for branch in discovery_predicate_variants(operand))
        return tuple(and_predicates(parts) for parts in combinations)
    return (predicate,)


def realize_predicate(
    predicate: Predicate, *, endpoint: EndpointCapability, graph: CapabilityGraph,
    constraints: tuple[RequestConstraintCapability, ...] | None = None,
    sql_join: SqlJoinCapability | None = None,
) -> PredicateRealization:
    """Realize declared filters, including numeric SQL/Elasticsearch conjunctions.

    Structured queries admit only fully translated comparisons/conjunctions. Unsupported
    types, qualifiers, OR/NOT, or leaves cannot silently broaden discovery. The
    existing required-parameter check then defers the missing conditions before
    binding. These results retain a full normalized recheck as scientific evidence.
    """
    available = constraints if constraints is not None else graph.request_constraints_for(
        endpoint.broker, endpoint.origin, endpoint.endpoint,
    )
    available = tuple(item for item in available if item.sql_column is None
                      or item.sql_column.split(".")[0] == item.sql_order_by.split(".")[0]
                      or sql_join is not None and item.sql_order_by == sql_join.left
                      and item.sql_column.split(".")[0] == sql_join.right.split(".")[0])
    sql = tuple(item for item in available if item.sql_column is not None
                and (item.broker, item.origin, item.endpoint) == (endpoint.broker, endpoint.origin, endpoint.endpoint))
    structured = tuple(item for item in available if item.elasticsearch_field is not None
                       and (item.broker, item.origin, item.endpoint) == (endpoint.broker, endpoint.origin, endpoint.endpoint))
    result = _realize_predicate(predicate, endpoint=endpoint, graph=graph, constraints=available)
    if not sql and not structured:
        if result.pushdown is not None and result.residual is not None:
            pushed = {
                (ref.semantic_type, ref.producer, ref.channel)
                for ref in iter_semantic_references(result.pushdown)
            }
            residual = {
                (ref.semantic_type, ref.producer, ref.channel)
                for ref in iter_semantic_references(result.residual)
            }
            if pushed & residual:
                # Native object selection does not bind an individual returned
                # assertion. Recheck the original conjunction locally so a
                # different class/version/measurement cannot supply its score.
                return result.model_copy(update={"residual": predicate})
        return result
    def leaves(value):
        if isinstance(value, BooleanPredicate) and value.operator == "and":
            return tuple(leaf for operand in value.operands for leaf in leaves(operand))
        return (value,)

    # An inexact native equality is still translated, with a residual recheck.
    # Unsupported leaves must never ride along behind a valid WHERE/window.
    if result.pushdown is None or any(leaf not in leaves(result.pushdown) for leaf in leaves(predicate)):
        return PredicateRealization(residual=predicate)
    if sql_join is not None:
        references = tuple(iter_semantic_references(result.pushdown))
        if not any(item.sql_column and item.sql_column.split(".")[0] == sql_join.right.split(".")[0]
                   and any(ref.ontology_path == canonical_semantic_path(item.semantic_path)
                           for ref in references) for item in sql):
            # An inner join is authorized by a positive translated condition on
            # its material; otherwise it could silently remove missing rows.
            return PredicateRealization(residual=predicate)
    params = dict(result.params)
    for parameter in {item.parameter for item in sql}:
        if parameter in params:
            ordering = {item.sql_order_by for item in sql if item.parameter == parameter}
            if len(ordering) != 1 or None in ordering:
                return PredicateRealization(residual=predicate)
            if sql_join is not None:
                params[parameter] = f"({sql_join.left} = {sql_join.right}) AND ({params[parameter]})"
            params[parameter] += " ORDER BY " + next(iter(ordering))
    residual = predicate
    if any(item.elasticsearch_identity is not None and item.parameter in params for item in structured):
        residual = and_predicates((predicate, ExistsPredicate(reference=SemanticReference(
            semantic_type="summary", field_path="identity.object_id",
            producer=endpoint.origin, channel=endpoint.broker,
        ))))
    return PredicateRealization(pushdown=result.pushdown, params=params, residual=residual)


__all__ = ["realize_predicate"]
