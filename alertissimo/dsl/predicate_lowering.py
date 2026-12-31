"""Translate resolved DSL expressions into provider-independent IR predicates."""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone

from alertissimo.orchestration.ir.operations import Bound, Cone, Instant, Quantity, SkyMap, Subject
from alertissimo.orchestration.ir.predicates import (
    BooleanPredicate, SpatialRelation, TemporalRelation, and_predicates,
    ComparisonPredicate,
    ExistsPredicate,
    Expression as ArithmeticOperand,
    NotPredicate,
    Predicate,
    PredicateLiteral,
    SemanticReference,
)

from alertissimo.orchestration.ir.predicates import (
    AggregateOperand, ElementReference, QuantifierPredicate, validate_collection_predicate,
)
from alertissimo.data_layer.runtime.classification_headline import native_classification_reference, resolve_taxon
from alertissimo.data_layer.semantic_model.semantic_paths import output_taxon_path

from .expression import (
    AggregateExpression,
    ArithmeticExpression,
    QuantifierExpression,
    BooleanExpression,
    ComparisonExpression,
    ExistsExpression,
    Expression,
    LiteralExpression,
    NotExpression,
    ReferenceExpression, RelationExpression, parse_expression, map_references, _reference as parse_reference,
    UnitLiteralExpression,
    iter_references,
    ValueQuantifierExpression,
)
from .validation import resolve_expression_references


_COMPARISON_UNITS = frozenset({
    "deg", "arcmin", "arcsec", "mas", "s", "min", "h", "d", "nJy", "uJy", "mJy", "Jy",
    "mag", "pc", "kpc", "Mpc", "km/s", "Angstrom", "nm", "um", "eV", "keV",
    "Hz", "MHz", "GHz", "mas/yr",
})


class PredicateLoweringError(ValueError):
    """A syntactically valid expression is not ontology-grounded enough for IR."""


class ValueQuantifierDeferred(PredicateLoweringError):
    """An initial value condition needs evidence before a latest selection."""


class UnitLiteralError(PredicateLoweringError):
    """A threshold could not be converted to the field's declared unit."""


class ArithmeticOperandError(PredicateLoweringError):
    """An arithmetic operand is not a numeric literal or scalar reference."""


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
        set_name=reference.set_name,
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



def _unit_literal(literal: UnitLiteralExpression, other, collection, semantic_paths) -> PredicateLiteral:
    from alertissimo.data_layer.transforms.astropy import convert_comparison_quantity
    from alertissimo.orchestration.ir.predicates import _collection_paths

    if literal.unit not in _COMPARISON_UNITS:
        raise UnitLiteralError(f"unsupported comparison unit {literal.unit!r} in {literal.text!r}")
    if not math.isfinite(literal.value):
        raise UnitLiteralError(f"unit literal {literal.text!r} must be finite")

    if isinstance(other, AggregateOperand) and other.function == "count":
        raise UnitLiteralError(f"count has no declared unit for {literal.text!r}")
    if isinstance(other, AggregateOperand):
        other = other.reference
    if not isinstance(other, (SemanticReference, ElementReference)):
        raise UnitLiteralError(f"unit literal {literal.text!r} requires a comparison with an ontology field")

    path = _operand_path(other, collection)
    paths = semantic_paths if callable(getattr(semantic_paths, "field_unit", None)) else _collection_paths()
    target = paths.field_unit(path)
    if target is None:
        raise UnitLiteralError(f"field {path!r} has no declared unit for {literal.text!r}")
    if target == "mjd":
        # An epoch is a point in time; a duration or any other unit is not one.
        raise UnitLiteralError(
            f"{path!r} is an epoch (MJD) and takes a plain MJD number, not {literal.text!r}; "
            "to select by time, use within"
        )
    try:
        value = convert_comparison_quantity(literal.value, literal.unit, target)
    except ValueError as error:
        raise UnitLiteralError(
            f"cannot compare {literal.text!r} with {path!r} in {target!r}: {error}"
        ) from error
    if not math.isfinite(value):
        raise UnitLiteralError(f"unit literal {literal.text!r} is not finite after conversion to {target!r}")
    return PredicateLiteral(value=value, authored_literal=literal.text)


def _operand_path(reference, collection):
    if isinstance(reference, ElementReference):
        head = collection.qualified_record_type
        return ".".join(part for part in (head, collection.field_path, reference.field_path) if part)
    return reference.qualified_record_type + "." + reference.field_path


def _arithmetic_comparison(left, right, resolve_operand, collection, paths):
    """Infer result units and convert operands before emitting a local comparison."""
    from astropy import units as u

    dimensionless = u.dimensionless_unscaled
    aliases = {"days": u.d, "sec": u.s, "dimensionless": dimensionless}
    epoch = "mjd"

    def convert(value, source, target):
        if source is None or target is None or source == target:
            return value
        if epoch in (source, target) or not source.is_equivalent(target):
            raise UnitLiteralError(f"cannot combine arithmetic operands in {str(source) or 'dimensionless'} "
                                   f"and {str(target) or 'dimensionless'}")
        factor = float(source.to(target))
        if isinstance(value, PredicateLiteral):
            try:
                converted = value.value * factor
            except OverflowError:
                converted = math.inf
            if not math.isfinite(converted):
                raise UnitLiteralError("arithmetic unit literal is not finite after conversion")
            return value.model_copy(update={"value": converted})
        return ArithmeticOperand(operator="times", operands=(value, PredicateLiteral(value=factor)))

    def lower(node):
        if isinstance(node, ArithmeticExpression):
            left, left_unit = lower(node.operands[0])
            right, right_unit = lower(node.operands[1])
            operator = node.operator
            if operator == "divide" and isinstance(right, PredicateLiteral) and right.value == 0:
                raise ArithmeticOperandError("division by zero")
            if epoch in (left_unit, right_unit):
                if operator == "minus" and left_unit == epoch and right_unit != epoch:
                    if right_unit is None or not right_unit.is_equivalent(u.d):
                        raise UnitLiteralError("an MJD epoch can only be shifted by a duration")
                    return ArithmeticOperand(operator=operator, operands=(left, convert(right, right_unit, u.d))), epoch
                if operator != "minus" or left_unit != right_unit:
                    raise UnitLiteralError("MJD epochs in arithmetic must be subtracted from one another")
                return ArithmeticOperand(operator=operator, operands=(left, right), epoch_difference=True), u.d
            if operator in {"plus", "minus"}:
                unit = left_unit if left_unit is not None else right_unit
                right = convert(right, right_unit, unit)
            elif left_unit is None and right_unit is None:
                unit = None
            else:
                lhs = left_unit if left_unit is not None else dimensionless
                rhs = right_unit if right_unit is not None else dimensionless
                unit = lhs * rhs if operator == "times" else lhs / rhs
            result = ArithmeticOperand(operator=operator, operands=(left, right))
            if unit is not None and unit.is_equivalent(dimensionless):
                return convert(result, unit, dimensionless), dimensionless
            return result, unit
        if isinstance(node, UnitLiteralExpression):
            if node.unit not in _COMPARISON_UNITS:
                raise UnitLiteralError(f"unsupported comparison unit {node.unit!r} in {node.text!r}")
            if not math.isfinite(node.value):
                raise UnitLiteralError(f"unit literal {node.text!r} must be finite")
            return PredicateLiteral(value=node.value, authored_literal=node.text), u.Unit(node.unit)
        if isinstance(node, LiteralExpression):
            if type(node.value) not in (int, float) or (
                type(node.value) is float and not math.isfinite(node.value)
            ):
                raise ArithmeticOperandError("arithmetic requires finite numeric operands")
            return PredicateLiteral(value=node.value), None
        if not isinstance(node, ReferenceExpression):
            raise ArithmeticOperandError("arithmetic takes field references and numeric literals")
        reference = resolve_operand(node, collection=collection)
        path = _operand_path(reference, collection)
        if not paths.is_scalar_path(path):
            head, _, tail = path.partition(".")
            qualified = path if "@" in head else f"{head}@dsl.{tail}"
            if not paths.is_valid(qualified):
                raise PredicateLoweringError(f"condition path is not valid in the ontology: {path!r}")
            raise ArithmeticOperandError(f"arithmetic requires a scalar field: {path!r}")
        unit = paths.field_unit(path)
        if unit in {None, epoch}:
            return reference, epoch if unit == epoch else dimensionless
        try:
            return reference, aliases[unit] if unit in aliases else u.Unit(unit)
        except ValueError as error:
            raise UnitLiteralError(f"field {path!r} has no usable arithmetic unit ({unit})") from error

    lhs, lhs_unit = lower(left)
    rhs, rhs_unit = lower(right)
    if isinstance(lhs, PredicateLiteral):
        return convert(lhs, lhs_unit, rhs_unit), rhs
    return lhs, convert(rhs, rhs_unit, lhs_unit)


def time_anchor(text: str) -> Instant:
    if text.casefold() == "now":
        return Instant(kind="now")
    try:
        instant = (datetime.combine(date.fromisoformat(text), time.min, timezone.utc)
                   if len(text) == 10 else datetime.fromisoformat(text))
        return Instant(kind="at", at=instant)
    except ValueError as error:
        raise PredicateLoweringError(f"invalid time anchor {text!r}; use now or a timezone-aware time") from error


def directional_interval(subject, anchor, direction, duration=None):
    if duration is None:
        bound = Bound(anchor=anchor)
        return TemporalRelation(subject=subject, start=bound if direction == "after" else None,
                                end=bound if direction == "before" else None)
    offsets = {"before": (-duration, timedelta()), "after": (timedelta(), duration),
               "of": (-duration, duration)}
    start, end = offsets[direction]
    return TemporalRelation(subject=subject, start=Bound(anchor=anchor, offset=start),
                            end=Bound(anchor=anchor, offset=end))


def _lower_relation(node, bindings):
    def subject(reference, *, spatial=False):
        name = reference.root.casefold()
        if name not in bindings:
            if not bindings and not spatial and name in {"measurement", "time"}:
                return Subject(grain="measurement")
            raise PredicateLoweringError(f"relation requires a named set or binding, got {name!r}")
        binding = bindings[name]
        if not spatial and binding.grain not in {"measurement", "event"}:
            raise PredicateLoweringError(f"time relation requires time anchors; {name!r} has no measurement binding")
        expected = ("position",) if spatial else ("time", "mjd")
        if reference.path and reference.path != expected:
            raise PredicateLoweringError(f"use {name}.{'.'.join(expected)} in this relation")
        return Subject(set=name, grain=binding.grain, element=binding.element)

    distance = node.distance
    if node.relation == "skymap":
        left = subject(node.subject, spatial=True)
        name = node.anchor.root.casefold()
        binding = bindings.get(name)
        if binding is None or binding.grain != "event" or node.anchor.path != ("skymap",):
            raise PredicateLoweringError("a credible region requires an event set's .skymap")
        if left.grain == "event":
            raise PredicateLoweringError("a sky-map position must come from an object or measurement")
        pin = time_anchor(node.skymap_as_of).at if node.skymap_as_of is not None else None
        if node.skymap_as_of is not None and pin is None:
            raise PredicateLoweringError("sky-map as of requires a fixed timestamp")
        return SpatialRelation(subject=left, region=SkyMap(
            of=Subject(set=name, grain="event"), level=node.credible_level,
            version=node.skymap_version, as_of=pin,
        ))
    if node.relation == "inside":
        left = subject(node.subject, spatial=True)
        right = subject(node.anchor, spatial=True)
        if left.set == right.set or distance.unit.lower() not in {"arcsec", "arcmin", "deg"} or distance.value <= 0:
            raise PredicateLoweringError("inside requires distinct subjects and a positive angular radius")
        return SpatialRelation(subject=left, region=Cone(center=right,
            radius=Quantity(value=distance.value, unit=distance.unit.lower())))
    anchor = node.anchor
    if isinstance(anchor, ReferenceExpression) and anchor.root.casefold() != "now":
        anchor = Instant(kind="of", of=subject(anchor))
    else:
        anchor = time_anchor(anchor if isinstance(anchor, str) else anchor.root)
    duration = None
    if distance is not None:
        seconds = {"s": 1, "min": 60, "h": 3600, "d": 86400, "w": 604800}
        if distance.unit.lower() not in seconds or distance.value <= 0:
            raise PredicateLoweringError("within requires a positive time duration")
        duration = timedelta(seconds=distance.value * seconds[distance.unit.lower()])
    relation = directional_interval(subject(node.subject), anchor, node.relation, duration)
    if not bindings:
        from alertissimo.orchestration.ir.predicates import measurement_interval
        return measurement_interval(relation)
    return relation


def _point_scope(reference):
    return and_predicates(ComparisonPredicate(operator="=", left=ElementReference(field_path=f"provenance.{key}"),
                                             right=PredicateLiteral(value=value))
                          for key, value in (("origin", reference.element_origin), ("broker", reference.element_broker))
                          if value is not None)


def lower_expression_predicate(
    expression: Expression | str,
    record_types: frozenset[str],
    *,
    scoped_noun: str | None = None,
    scoped_producer: str | None = None,
    scoped_channel: str | None = None,
    semantic_paths=None,
    origins: tuple[str, ...] = (),
    before_latest: bool = False,
    bindings=None,
    require_subjects=False,
) -> Predicate:
    """Resolve semantic scope and lower one DSL expression into canonical IR."""

    bindings = bindings or {}
    if bindings:
        def qualify(ref):
            name = ref.root.casefold()
            if name not in bindings:
                if require_subjects and ref.root in record_types:
                    raise PredicateLoweringError("match conditions must name a set or binding")
                return ref
            if not ref.path:
                raise PredicateLoweringError(f"{name!r} requires a field path")
            path = ".".join(ref.path)
            if bindings[name].grain == "measurement" and not path.startswith("measurement."):
                path = "measurement." + path
            return parse_reference(path).model_copy(update={"set_name": name})

        parsed = parse_expression(expression) if isinstance(expression, str) else expression
        expression = map_references(parsed, qualify)
    resolved = resolve_expression_references(
        expression,
        record_types,
        scoped_noun=scoped_noun,
        scoped_producer=scoped_producer,
        scoped_channel=scoped_channel,
        semantic_paths=semantic_paths,
    )

    from alertissimo.orchestration.ir.predicates import _collection_paths
    paths = semantic_paths if hasattr(semantic_paths, "array_boundaries") else _collection_paths()

    def value_count(quantifier, reference, condition, scope=None):
        if before_latest:
            raise ValueQuantifierDeferred("initial value quantification with latest requires complete selection scheduling")
        every = quantifier == "every"
        if every:
            condition = NotPredicate(operand=condition) if condition is not None else ComparisonPredicate(
                operator="=", left=PredicateLiteral(value=True), right=PredicateLiteral(value=False),
            )
        return ComparisonPredicate(
            operator="=" if every else ">=",
            left=AggregateOperand(function="count", reference=reference,
                                  condition=and_predicates((scope, condition)),
                                  member_scope=scope if every else None,
                                  combine=True, require_members=True),
            right=PredicateLiteral(value=0 if every else 1),
        )

    def arithmetic_point_scope(references):
        point_origins = {ref.element_origin for ref in references if ref.element_origin is not None}
        point_brokers = {ref.element_broker for ref in references if ref.element_broker is not None}
        if len(point_origins) > 1 or len(point_brokers) > 1:
            raise ArithmeticOperandError("arithmetic paths in a collection must refer to the same survey and broker")
        return _point_scope(references[0].model_copy(update={
            "element_origin": next(iter(point_origins), None),
            "element_broker": next(iter(point_brokers), None),
        }))

    def value_projection(node, *, explicit):
        operands = (node.left, node.right) if isinstance(node, ComparisonExpression) else (node.operand,)
        references = [ref for value in operands for ref in iter_references(value, include_collections=False)]
        scopes = []
        for ref in references:
            absolute = SemanticReference(
                semantic_type=ref.record_type, field_path=ref.field_path, producer=ref.producer, channel=ref.channel, set_name=ref.set_name,
            ) if ref.record_type is not None else None
            if absolute is None:
                if explicit:
                    raise PredicateLoweringError("value quantification requires an ontology path")
                continue
            boundaries = paths.array_boundaries(absolute.ontology_path)
            field = next((item.partition(".")[2] for item in reversed(boundaries)
                          if item != absolute.ontology_path), "")
            scopes.append(absolute.model_copy(update={"field_path": field}))
        if explicit and not scopes:
            raise PredicateLoweringError("value quantification requires an ontology path")
        if not scopes or (not explicit and not any(scope.field_path for scope in scopes)):
            return None
        if len(scopes) != len(references) or any(scope != scopes[0] for scope in scopes):
            raise PredicateLoweringError("value comparison requires paths in the same collection")
        collection = scopes[0]
        if isinstance(node, ComparisonExpression) and any(
            not paths.is_scalar_path(ref.record_type + "." + ref.field_path) for ref in references
        ):
            raise PredicateLoweringError("value comparison requires a scalar path")

        def relative(ref):
            components = ref.path[len(collection.field_path.split(".")):] if collection.field_path else ref.path
            if not components:
                raise PredicateLoweringError("value comparison requires a leaf below the collection")
            return ReferenceExpression(root=components[0], path=components[1:])

        if isinstance(node, ExistsExpression):
            condition = (lower(node.model_copy(update={"operand": relative(node.operand)}), collection=collection)
                         if node.operand.field_path else None)
        else:
            condition = lower(map_references(node, relative), collection=collection)
        arithmetic = any(isinstance(value, ArithmeticExpression) for value in operands)
        scope = arithmetic_point_scope(references) if arithmetic else _point_scope(references[0])
        return collection, condition, scope

    def operand(value, *, collection=None):
        if isinstance(value, AggregateExpression):
            if collection is not None:
                raise PredicateLoweringError("nested aggregates are not part of the beta DSL")
            reference = _reference(value.reference)
            return AggregateOperand(function=value.function, reference=reference, combine=True,
                                    condition=and_predicates((_point_scope(value.reference),
                                               lower(value.condition, collection=reference)
                                               if value.condition is not None else None)))
        if collection is not None and isinstance(value, ReferenceExpression):
            return ElementReference(field_path=".".join((value.root, *value.path)))
        return _operand(value)

    def lower(node, *, collection=None) -> Predicate:
        if isinstance(node, RelationExpression):
            return _lower_relation(node, bindings)
        if isinstance(node, ValueQuantifierExpression):
            if collection is not None:
                raise PredicateLoweringError("value quantifiers require an absolute collection outside an element scope")
            if node.collection is not None:
                reference = _reference(node.collection)
                condition = lower(node.operand, collection=reference)
                scope = _point_scope(node.collection)
            else:
                reference, condition, scope = value_projection(node.operand, explicit=True)
            return value_count(node.quantifier, reference, condition, scope)
        if collection is None and isinstance(node, (ComparisonExpression, ExistsExpression)):
            projection = value_projection(node, explicit=False)
            if projection is not None:
                return value_count("any", *projection)
        if isinstance(node, QuantifierExpression):
            return QuantifierPredicate(quantifier=node.quantifier, parameter=node.parameter,
                                       values=node.values, operand=lower(node.operand, collection=collection))
        if isinstance(node, ComparisonExpression):
            if isinstance(node.left, ArithmeticExpression) or isinstance(node.right, ArithmeticExpression):
                left, right = _arithmetic_comparison(node.left, node.right, operand, collection, paths)
            elif isinstance(node.left, UnitLiteralExpression):
                right = None if isinstance(node.right, UnitLiteralExpression) else operand(node.right, collection=collection)
                left = _unit_literal(node.left, right, collection, semantic_paths)
            elif isinstance(node.right, UnitLiteralExpression):
                left = operand(node.left, collection=collection)
                right = _unit_literal(node.right, left, collection, semantic_paths)
            else:
                left = operand(node.left, collection=collection)
                right = operand(node.right, collection=collection)
            for reference, literal in ((left, right), (right, left)):
                path = (reference.ontology_path if isinstance(reference, SemanticReference) else
                        collection.ontology_path + "." + reference.field_path
                        if isinstance(reference, ElementReference) else "")
                if path == "classification.best.taxon" or output_taxon_path(path):
                    if node.operator not in {"=", "!="} or not isinstance(literal, PredicateLiteral):
                        raise PredicateLoweringError(
                            f"{path} requires = or != with an alias or code; "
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
                operands=tuple(lower(item, collection=collection) for item in node.operands),
            )
        if isinstance(node, NotExpression):
            return NotPredicate(operand=lower(node.operand, collection=collection))
        if isinstance(node, ExistsExpression):
            return ExistsPredicate(reference=operand(node.operand, collection=collection))
        raise PredicateLoweringError(
            f"unsupported expression node {type(node).__name__}"
        )

    result = lower(resolved)
    validate_collection_predicate(result, semantic_paths=semantic_paths, origins=origins,
                                  require_photometric_bands=True)
    return result


__all__ = ["PredicateLoweringError", "lower_expression_predicate"]
