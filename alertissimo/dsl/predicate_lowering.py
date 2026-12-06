"""Translate resolved DSL expressions into provider-independent IR predicates."""

from __future__ import annotations

from alertissimo.orchestration.ir import (
    BooleanPredicate,
    ComparisonPredicate,
    ExistsPredicate,
    NotPredicate,
    Predicate,
    PredicateLiteral,
    SemanticReference,
)

from alertissimo.orchestration.ir.predicates import (
    AggregateOperand, ElementReference, QuantifierPredicate, validate_collection_predicate,
)
from alertissimo.data_layer.runtime.classification_headline import native_classification_reference, resolve_taxon

from .expression import (
    AggregateExpression,
    QuantifierExpression,
    BooleanExpression,
    ComparisonExpression,
    ExistsExpression,
    Expression,
    LiteralExpression,
    NotExpression,
    ReferenceExpression,
)
from .validation import resolve_expression_references


class PredicateLoweringError(ValueError):
    """A syntactically valid expression is not ontology-grounded enough for IR."""


def _reference(reference: ReferenceExpression) -> SemanticReference:
    if reference.record_type is None:
        raise PredicateLoweringError(
            f"expression reference {reference.root!r} is not grounded in an ontology record"
        )
    result = SemanticReference(
        semantic_type=reference.record_type,
        field_path=reference.field_path,
        producer=reference.producer,
        channel=reference.channel,
    )
    from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
    reject_renamed_output_path(result.qualified_record_type + "." + result.field_path)
    if result.semantic_type == "classification" and result.field_path.endswith(".best.taxon"):
        raise PredicateLoweringError("native taxon uses classification@producer:broker.best.taxon")
    if native_classification_reference(result) and result.channel is None:
        raise PredicateLoweringError("native classification interpretation requires classification@producer:broker")
    return result


def _operand(value: ReferenceExpression | LiteralExpression):
    if isinstance(value, ReferenceExpression):
        return _reference(value)
    return PredicateLiteral(value=value.value)


def lower_expression_predicate(
    expression: Expression | str,
    record_types: frozenset[str],
    *,
    scoped_noun: str | None = None,
    scoped_producer: str | None = None,
    scoped_channel: str | None = None,
    semantic_paths=None,
    origins: tuple[str, ...] = (),
) -> Predicate:
    """Resolve semantic scope and lower one DSL expression into canonical IR."""

    resolved = resolve_expression_references(
        expression,
        record_types,
        scoped_noun=scoped_noun,
        scoped_producer=scoped_producer,
        scoped_channel=scoped_channel,
        semantic_paths=semantic_paths,
    )

    def operand(value, *, element=False):
        if isinstance(value, AggregateExpression):
            if element:
                raise PredicateLoweringError("nested aggregates are not part of the beta DSL")
            return AggregateOperand(function=value.function, reference=_reference(value.reference),
                                    condition=(lower(value.condition, element=True)
                                               if value.condition is not None else None))
        if element and isinstance(value, ReferenceExpression):
            return ElementReference(field_path=".".join((value.root, *value.path)))
        return _operand(value)

    def lower(node, *, element=False) -> Predicate:
        if isinstance(node, QuantifierExpression):
            return QuantifierPredicate(quantifier=node.quantifier, parameter=node.parameter,
                                       values=node.values, operand=lower(node.operand, element=element))
        if isinstance(node, ComparisonExpression):
            left, right = operand(node.left, element=element), operand(node.right, element=element)
            for reference, literal in ((left, right), (right, left)):
                if (isinstance(reference, SemanticReference)
                        and reference.semantic_type == "classification"
                        and reference.field_path == "best.taxon"):
                    if node.operator not in {"=", "!="} or not isinstance(literal, PredicateLiteral):
                        raise PredicateLoweringError(
                            "classification.best.taxon requires = or != with an alias or code; "
                            f"got {node.operator} {getattr(literal, 'value', literal)!r}"
                        )
                    try:
                        resolved_literal = PredicateLiteral(value=resolve_taxon(literal.value))
                    except ValueError as exc:
                        raise PredicateLoweringError(str(exc)) from exc
                    if reference is left:
                        right = resolved_literal
                    else:
                        left = resolved_literal
                    break
            return ComparisonPredicate(operator=node.operator, left=left, right=right)
        if isinstance(node, BooleanExpression):
            return BooleanPredicate(
                operator=node.operator,
                operands=tuple(lower(item, element=element) for item in node.operands),
            )
        if isinstance(node, NotExpression):
            return NotPredicate(operand=lower(node.operand, element=element))
        if isinstance(node, ExistsExpression):
            return ExistsPredicate(reference=operand(node.operand, element=element))
        raise PredicateLoweringError(
            f"unsupported expression node {type(node).__name__}"
        )

    result = lower(resolved)
    validate_collection_predicate(result, semantic_paths=semantic_paths, origins=origins,
                                  require_photometric_bands=True)
    return result


__all__ = ["PredicateLoweringError", "lower_expression_predicate"]
