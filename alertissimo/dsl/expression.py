"""Formal scientific-predicate AST and parser for the declarative DSL."""

from __future__ import annotations

from ast import literal_eval
from functools import lru_cache
from importlib.resources import files
from typing import Annotated, Literal, TypeAlias
import json
import math
import re

from lark import Lark, Token, Transformer, Tree, UnexpectedInput
from lark.exceptions import VisitError
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ExpressionModel(BaseModel):
    """Strict immutable node in the scientific predicate expression AST."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpressionParseError(ValueError):
    """Formal expression-syntax error with location relative to the expression."""

    def __init__(
        self,
        message: str,
        *,
        line: int | None = None,
        column: int | None = None,
    ) -> None:
        self.message = message
        self.line = line
        self.column = column
        location = ""
        if line is not None:
            location = f"Line {line}"
            if column is not None:
                location += f", column {column}"
            location += ": "
        super().__init__(location + message)


class ReferenceExpression(ExpressionModel):
    """Semantic/path reference before or after ontology scope resolution."""

    kind: Literal["reference"] = "reference"
    root: str
    path: tuple[str, ...] = ()
    producer: str | None = None
    channel: str | None = None
    record_type: str | None = None
    resolution: Literal["unresolved", "absolute", "scoped"] = "unresolved"
    set_name: str | None = None
    element_origin: str | None = None
    element_broker: str | None = None

    @property
    def field_path(self) -> str:
        return ".".join(self.path)

    @property
    def semantic_record_type(self) -> str | None:
        if self.record_type is None:
            return None
        value = self.record_type
        if self.channel is not None:
            value += f"@{self.producer or '*'}:{self.channel}"
        elif self.producer is not None:
            value += f"@{self.producer}"
        return value


class LiteralExpression(ExpressionModel):
    kind: Literal["literal"] = "literal"
    value: str | int | float | bool


class UnitLiteralExpression(ExpressionModel):
    kind: Literal["unit_literal"] = "unit_literal"
    value: float
    unit: str
    text: str


class AggregateExpression(ExpressionModel):
    kind: Literal["aggregate"] = "aggregate"
    function: Literal["count"]
    reference: ReferenceExpression
    condition: "Expression | None" = None


class RelationExpression(ExpressionModel):
    kind: Literal["relation"] = "relation"
    subject: ReferenceExpression
    relation: Literal["inside", "skymap", "before", "after", "of"]
    anchor: ReferenceExpression | str
    distance: UnitLiteralExpression | None = None
    credible_level: float | None = None
    skymap_version: str | None = None
    skymap_as_of: str | None = None


class ArithmeticExpression(ExpressionModel):
    kind: Literal["arithmetic"] = "arithmetic"
    operator: Literal["plus", "minus", "times", "divide"]
    operands: tuple["OperandExpression", "OperandExpression"]


OperandExpression: TypeAlias = Annotated[
    ReferenceExpression | LiteralExpression | UnitLiteralExpression | AggregateExpression | ArithmeticExpression,
    Field(discriminator="kind"),
]


class ComparisonExpression(ExpressionModel):
    kind: Literal["comparison"] = "comparison"
    operator: Literal["=", "!=", "<", "<=", ">", ">="]
    left: OperandExpression
    right: OperandExpression

    @model_validator(mode="after")
    def numeric_aggregate_comparison(self):
        for aggregate, other in ((self.left, self.right), (self.right, self.left)):
            if isinstance(aggregate, AggregateExpression) and not (
                isinstance(other, UnitLiteralExpression)
                or (isinstance(other, LiteralExpression)
                    and (type(other.value) is int or type(other.value) is float and math.isfinite(other.value)))
            ):
                raise ValueError("an aggregate must be compared with a finite numeric literal")
        return self


class BooleanExpression(ExpressionModel):
    kind: Literal["boolean"] = "boolean"
    operator: Literal["and", "or"]
    operands: tuple["Expression", ...]

    @model_validator(mode="after")
    def require_multiple_operands(self) -> "BooleanExpression":
        if len(self.operands) < 2:
            raise ValueError("boolean expression requires at least two operands")
        return self


class NotExpression(ExpressionModel):
    kind: Literal["not"] = "not"
    operand: "Expression"


class ExistsExpression(ExpressionModel):
    kind: Literal["exists"] = "exists"
    operand: ReferenceExpression


class QuantifierExpression(ExpressionModel):
    kind: Literal["quantifier"] = "quantifier"
    quantifier: Literal["any", "every"]
    parameter: Literal["band", "output"] | tuple[Literal["positive"], Literal["reference"]]
    values: tuple[str, ...] | None = None
    operand: "Expression"

    @model_validator(mode="after")
    def explicit_domain(self):
        if isinstance(self.parameter, tuple) and self.values is not None:
            raise ValueError("contest quantifiers use delivered pairs and do not take an explicit domain")
        if self.values is not None and (not self.values or len(set(self.values)) != len(self.values)):
            raise ValueError("quantifier values must be nonempty and duplicate-free")
        return self


class ValueQuantifierExpression(ExpressionModel):
    kind: Literal["value_quantifier"] = "value_quantifier"
    quantifier: Literal["any", "every"]
    collection: ReferenceExpression | None = None
    operand: "Expression"

    @model_validator(mode="after")
    def prefix_operand(self):
        if self.collection is None and not isinstance(self.operand, (ComparisonExpression, ExistsExpression)):
            raise ValueError("a prefix value quantifier requires a comparison or existence test")
        return self


Expression: TypeAlias = Annotated[
    ComparisonExpression | BooleanExpression | NotExpression | ExistsExpression | QuantifierExpression | ValueQuantifierExpression | RelationExpression,
    Field(discriminator="kind"),
]

AggregateExpression.model_rebuild()
ArithmeticExpression.model_rebuild()
ComparisonExpression.model_rebuild()
BooleanExpression.model_rebuild()
NotExpression.model_rebuild()
QuantifierExpression.model_rebuild()
ValueQuantifierExpression.model_rebuild()


def expression_grammar_text() -> str:
    """Return the hand-authored predicate grammar used by the production parser."""

    return files("alertissimo.dsl").joinpath("expression.lark").read_text(
        encoding="utf-8"
    )


@lru_cache(maxsize=1)
def _expression_parser() -> Lark:
    return Lark(
        expression_grammar_text(),
        parser="lalr",
        lexer="contextual",
        propagate_positions=True,
    )


def _reference(raw: str) -> ReferenceExpression:
    head, *path = raw.split(".")
    root, at, qualifiers = head.partition("@")
    producer: str | None = None
    channel: str | None = None
    if at:
        producer, colon, channel_value = qualifiers.partition(":")
        if colon:
            channel = channel_value or None
    return ReferenceExpression(
        root=root,
        path=tuple(path),
        producer=producer.lower() if producer and producer != "*" else None,
        channel=channel.lower() if channel else None,
    )


class _ExpressionTransformer(Transformer):
    def start(self, items):
        return items[0]

    def reference(self, items):
        return _reference(str(items[0]))

    def string(self, items):
        return LiteralExpression(value=literal_eval(str(items[0])))

    def number(self, items):
        raw = str(items[0])
        value = (
            float(raw)
            if any(marker in raw.lower() for marker in (".", "e"))
            else int(raw)
        )
        return LiteralExpression(value=value)

    def unit_number(self, items):
        text = str(items[0])
        unit = re.search(r"[A-Za-z]+(?:/[A-Za-z]+)?$", text)
        return UnitLiteralExpression(value=float(text[:unit.start()]), unit=unit.group(), text=text)

    def true(self, _items):
        return LiteralExpression(value=True)

    def false(self, _items):
        return LiteralExpression(value=False)

    def before_direction(self, _items):
        return "before"

    def after_direction(self, _items):
        return "after"

    def of_direction(self, _items):
        return "of"

    def time_direction(self, items):
        return items[0]

    def quoted_time_anchor(self, items):
        return literal_eval(str(items[0]))

    def bare_time_anchor(self, items):
        return str(items[0])

    def spatial_relation(self, items):
        subject, distance, anchor = items
        return RelationExpression(subject=subject, relation="inside", anchor=anchor,
                                  distance=self.unit_number([distance]))

    def skymap_version(self, items):
        return {"skymap_version": literal_eval(str(items[0]))}

    def skymap_as_of(self, items):
        timestamp = str(items[0])
        return {"skymap_as_of": literal_eval(timestamp) if timestamp.startswith(('"', "'")) else timestamp}

    def skymap_relation(self, items):
        subject, anchor, *rest = items
        pins = rest[0] if len(rest) == 2 else {}
        return RelationExpression(subject=subject, relation="skymap", anchor=anchor,
                                  credible_level=float(str(rest[-1])[:-1]) / 100, **pins)

    def timed_relation(self, items):
        subject, duration, direction, anchor = items
        return RelationExpression(subject=subject, relation=direction, anchor=anchor,
                                  distance=self.unit_number([duration]))

    def one_sided_relation(self, items):
        subject, direction, anchor = items
        return RelationExpression(subject=subject, relation=direction, anchor=anchor)

    def arithmetic(self, items):
        operators = {"+": "plus", "-": "minus", "−": "minus", "*": "times", "/": "divide"}
        left = items[0]
        for operator, right in zip(items[1::2], items[2::2]):
            left = ArithmeticExpression(operator=operators[str(operator)], operands=(left, right))
        return left

    def comparison(self, items):
        return ComparisonExpression(
            left=items[0],
            operator=str(items[1]),
            right=items[2],
        )

    def count_aggregate(self, items):
        reference = next(item for item in items if isinstance(item, ReferenceExpression))
        condition = next((item for item in items if isinstance(item, ExpressionModel)
                          and not isinstance(item, ReferenceExpression)), None)
        return AggregateExpression(function="count", reference=reference, condition=condition)

    def scoped_value_quantifier(self, items):
        quantifier, collection, operand = items
        return ValueQuantifierExpression(quantifier=quantifier, collection=collection, operand=operand)

    def comparison_value_quantifier(self, items):
        quantifier, comparison = items
        return ValueQuantifierExpression(quantifier=quantifier, operand=comparison)

    def existence_value_quantifier(self, items):
        quantifier, operand = items
        return ValueQuantifierExpression(quantifier=quantifier, operand=operand)

    def any_kind(self, _items):
        return "any"

    def every_kind(self, _items):
        return "every"

    def domain_restriction(self, items):
        return tuple(str(item) for item in items if item is not None)

    def quantifier(self, items):
        parameters = tuple(str(item)[1:-1] for item in items if isinstance(item, Token) and item.type == "PARAMETER")
        if (len(parameters) > 1 or {"positive", "reference"}.intersection(parameters)) and parameters != ("positive", "reference"):
            raise ValueError("contest quantifiers are written `for any|every {positive}, {reference}`")
        quantifier = next(item for item in items if type(item) is str)
        values = next((item for item in items if isinstance(item, tuple)), None)
        if len(parameters) == 2 and values is not None:
            raise ValueError("contest quantifiers use delivered pairs and do not take an explicit domain")
        operand = next(item for item in items if isinstance(item, ExpressionModel))
        return QuantifierExpression(quantifier=quantifier, parameter=parameters[0] if len(parameters) == 1 else parameters,
                                    values=values, operand=operand)

    def grouped(self, items):
        return items[0]

    def not_expr(self, items):
        operand = next(item for item in items if not isinstance(item, Token))
        return NotExpression(operand=operand)

    def and_expr(self, items):
        operands = tuple(item for item in items if not isinstance(item, Token))
        if len(operands) == 1:
            return operands[0]
        return BooleanExpression(operator="and", operands=operands)

    def or_expr(self, items):
        operands = tuple(item for item in items if not isinstance(item, Token))
        if len(operands) == 1:
            return operands[0]
        return BooleanExpression(operator="or", operands=operands)

    def exists_prefix(self, items):
        operand = next(
            item for item in items if isinstance(item, ReferenceExpression)
        )
        return ExistsExpression(operand=operand)

    def exists_suffix(self, items):
        operand = next(
            item for item in items if isinstance(item, ReferenceExpression)
        )
        return ExistsExpression(operand=operand)


_TRANSFORMER = _ExpressionTransformer()


@lru_cache(maxsize=1)
def _native_slash_feature_names() -> frozenset[str]:
    from alertissimo.data_layer.paths import PROVIDERS_ROOT
    from alertissimo.data_layer.runtime.mapping_schema import _load_yaml

    return frozenset(
        name
        for declaration in PROVIDERS_ROOT.glob("*/*/feature_names.yaml")
        for names in _load_yaml(declaration)["names"].values()
        for name in names
        if "/" in name
    )


def _parse_tree(text: str) -> Tree:
    value = text.strip()
    special_tokens = (
        r"""(?P<skip>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|#[^\r\n]*)"""
        r"|(?P<extremum>(?<![\w.@:])(min|max)(?:\s|\#[^\r\n]*(?:\r?\n|$))*\()"
        r"|(?P<band>\{filter\})"
        r"|(?<![\w@:-])feature\.(?P<native_feature>[A-Za-z0-9_-]+/[A-Za-z0-9_/-]+)(?![\w./-])"
    )
    for token in re.finditer(special_tokens, value, flags=re.IGNORECASE):
        if token.group("extremum"):
            raise ExpressionParseError(
                "min/max are retired in DSL v44: use any x < c or every x > c for min. "
                "use any x > c or every x < c for max"
            )
        if token.group("band"):
            raise ExpressionParseError("use {band} in place of {filter} in DSL v44")
        name = token.group("native_feature")
        if name and name in _native_slash_feature_names():
            # Preserve the surface parser's spelling hint for a known native
            # feature such as Power_rate_1/2. A spaced slash remains division.
            slash = token.start("native_feature") + name.index("/")
            raise ExpressionParseError(
                "invalid expression syntax", line=value.count("\n", 0, slash) + 1,
                column=slash - value.rfind("\n", 0, slash),
            )
    if not value:
        raise ExpressionParseError("expression cannot be empty")
    try:
        return _expression_parser().parse(value)
    except UnexpectedInput as exc:
        raise ExpressionParseError(
            "invalid expression syntax",
            line=getattr(exc, "line", None),
            column=getattr(exc, "column", None),
        ) from exc


def _parse_predicate_tree(tree: Tree) -> Expression:
    if next(tree.find_data("provider_selection"), None) is not None:
        raise ExpressionParseError("native and topic are only allowed in a search or filter")
    try:
        result = _TRANSFORMER.transform(tree)
    except VisitError as exc:
        raise ExpressionParseError(str(exc.orig_exc)) from exc
    except (ValueError, SyntaxError) as exc:
        raise ExpressionParseError(str(exc)) from exc

    if not isinstance(
        result,
        (ComparisonExpression, BooleanExpression, NotExpression, ExistsExpression, QuantifierExpression, ValueQuantifierExpression, RelationExpression),
    ):
        raise ExpressionParseError("parser did not produce a predicate expression")
    return result


def parse_expression(text: str) -> Expression:
    """Parse one predicate expression without resolving ontology semantics."""
    return _parse_predicate_tree(_parse_tree(text))


def parse_initial_where(text: str) -> tuple[str | None, tuple[str, str, str | None] | None]:
    """Extract at most one provider selection and keep the local predicate text."""
    text = text.strip()
    tree = _parse_tree(text)
    selections = list(tree.find_data("provider_selection"))
    if not selections:
        _parse_predicate_tree(tree)
        return text, None
    if len(selections) != 1:
        raise ExpressionParseError("where allows at most one native or topic term")

    def ungroup(node):
        while node.data in {"start", "grouped", "or_expr", "and_expr"} and len(node.children) == 1:
            node = node.children[0]
        return node

    root = ungroup(tree)
    terms = [node for node in root.children if isinstance(node, Tree)] if root.data == "and_expr" else [root]
    selection, = selections
    if not any(ungroup(term) is selection for term in terms):
        raise ExpressionParseError("native or topic must be a top-level and term in where",
                                   line=selection.meta.line, column=selection.meta.column)
    kind, *qualification, quoted = selection.children
    broker = str(qualification[0].children[0]).lower() if qualification else None
    try:
        if quoted.type == "SINGLE_QUOTED_STRING":
            # Only the delimiter and backslash are escaped at this layer. Keep
            # other backslashes for the broker's own query language.
            payload = re.sub(r"\\(['\\])", r"\1", quoted[1:-1])
        else:
            payload = json.loads(str(quoted))
    except ValueError as exc:
        raise ExpressionParseError("native or topic requires a valid quoted string",
                                   line=quoted.line, column=quoted.column) from exc
    if not payload.strip():
        raise ExpressionParseError("native or topic requires non-empty text",
                                   line=quoted.line, column=quoted.column)
    local_terms = [term for term in terms if ungroup(term) is not selection]
    for term in local_terms:
        _parse_predicate_tree(term)
    residual = " and ".join(text[term.meta.start_pos:term.meta.end_pos] for term in local_terms)
    return residual or None, (str(kind).lower(), payload, broker)


def iter_references(expression: ExpressionModel, _collection: ReferenceExpression | None = None, *,
                    include_collections: bool = True):
    """Yield material references; element leaves inherit their aggregate's root."""
    if isinstance(expression, ReferenceExpression):
        if _collection is None:
            yield expression
        else:
            yield _collection.model_copy(update={
                "path": (*_collection.path, expression.root, *expression.path),
            })
    elif isinstance(expression, AggregateExpression) and include_collections:
        yield expression.reference
        if expression.condition is not None:
            yield from iter_references(expression.condition, expression.reference)
    elif isinstance(expression, ValueQuantifierExpression) and include_collections:
        if expression.collection is not None:
            yield expression.collection
        yield from iter_references(expression.operand, expression.collection or _collection)
    elif isinstance(expression, ComparisonExpression):
        yield from iter_references(expression.left, _collection, include_collections=include_collections)
        yield from iter_references(expression.right, _collection, include_collections=include_collections)
    elif isinstance(expression, (BooleanExpression, ArithmeticExpression)):
        for operand in expression.operands:
            yield from iter_references(operand, _collection, include_collections=include_collections)
    elif isinstance(expression, NotExpression) or (
        isinstance(expression, QuantifierExpression) and include_collections
    ):
        yield from iter_references(expression.operand, _collection, include_collections=include_collections)
    elif isinstance(expression, ExistsExpression):
        yield from iter_references(expression.operand, _collection, include_collections=include_collections)


def contains_collection_expression(expression: ExpressionModel) -> bool:
    if isinstance(expression, (AggregateExpression, QuantifierExpression, ValueQuantifierExpression)):
        return True
    if isinstance(expression, ComparisonExpression):
        return any(contains_collection_expression(item) for item in (expression.left, expression.right))
    if isinstance(expression, (BooleanExpression, ArithmeticExpression)):
        return any(contains_collection_expression(item) for item in expression.operands)
    if isinstance(expression, NotExpression):
        return contains_collection_expression(expression.operand)
    return False



def contains_quantity_expression(expression: ExpressionModel) -> bool:
    if isinstance(expression, (UnitLiteralExpression, ArithmeticExpression)):
        return True
    if isinstance(expression, ComparisonExpression):
        return contains_quantity_expression(expression.left) or contains_quantity_expression(expression.right)
    if isinstance(expression, (BooleanExpression, ArithmeticExpression)):
        return any(contains_quantity_expression(item) for item in expression.operands)
    if isinstance(expression, (NotExpression, QuantifierExpression, ValueQuantifierExpression)):
        return contains_quantity_expression(expression.operand)
    if isinstance(expression, AggregateExpression) and expression.condition is not None:
        return contains_quantity_expression(expression.condition)
    return False


def map_references(expression: ExpressionModel, mapper):
    """Map every syntactic reference, preserving aggregate and quantifier scope."""
    if isinstance(expression, ReferenceExpression):
        return mapper(expression)
    if isinstance(expression, (LiteralExpression, UnitLiteralExpression, RelationExpression)):
        return expression
    if isinstance(expression, AggregateExpression):
        return expression.model_copy(update={
            "reference": mapper(expression.reference),
            "condition": (map_references(expression.condition, mapper)
                          if expression.condition is not None else None),
        })
    if isinstance(expression, ComparisonExpression):
        return expression.model_copy(update={"left": map_references(expression.left, mapper),
                                             "right": map_references(expression.right, mapper)})
    if isinstance(expression, (BooleanExpression, ArithmeticExpression)):
        return expression.model_copy(update={"operands": tuple(map_references(item, mapper)
                                                               for item in expression.operands)})
    if isinstance(expression, ValueQuantifierExpression):
        return expression.model_copy(update={
            "collection": mapper(expression.collection) if expression.collection is not None else None,
            "operand": map_references(expression.operand, mapper),
        })
    if isinstance(expression, (NotExpression, QuantifierExpression)):
        return expression.model_copy(update={"operand": map_references(expression.operand, mapper)})
    if isinstance(expression, ExistsExpression):
        return expression.model_copy(update={"operand": mapper(expression.operand)})
    raise TypeError(f"unsupported expression node: {type(expression).__name__}")


__all__ = [
    "AggregateExpression", "QuantifierExpression", "contains_collection_expression",
    "ArithmeticExpression",
    "BooleanExpression",
    "ComparisonExpression",
    "ExistsExpression",
    "Expression",
    "ExpressionModel",
    "ExpressionParseError",
    "LiteralExpression",
    "UnitLiteralExpression",
    "NotExpression",
    "OperandExpression",
    "ReferenceExpression",
    "expression_grammar_text",
    "iter_references",
    "map_references",
    "parse_expression",
]
