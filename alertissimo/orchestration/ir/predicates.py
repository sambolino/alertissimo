"""Provider-independent semantic predicates used by orchestration IR.

These models are the canonical middle-layer representation of filtering intent.
They refer only to ontology record families/fields plus semantic qualifiers; they
never name provider endpoints or physical request parameters.
"""

from __future__ import annotations

from typing import Annotated, Literal, TypeAlias
from functools import lru_cache
import hashlib
from pathlib import Path
import math
import re

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_serializer, model_validator

from alertissimo.data_layer.semantic_model.semantic_paths import output_taxon_path

from .operations import Bound, Cone, NonEmptyStr, Region, SkyMap, Source, Subject


class PredicateModel(BaseModel):
    """Strict immutable base for semantic predicate nodes."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SemanticReference(PredicateModel):
    """One ontology reference, optionally qualified by producer/channel.

    ``semantic_type`` is the ontology record family (for example
    ``classification``). ``field_path`` is relative to that record. Empty
    ``field_path`` is allowed only for existence tests over the record family.
    """

    kind: Literal["reference"] = "reference"
    semantic_type: NonEmptyStr
    field_path: str = ""
    producer: NonEmptyStr | None = None
    channel: NonEmptyStr | None = None

    set_name: NonEmptyStr | None = None

    @model_serializer(mode="wrap")
    def serialize_reference(self, handler):
        data = handler(self)
        if self.set_name is None:
            data.pop("set_name", None)
        return data

    @field_validator("field_path")
    @classmethod
    def normalize_field_path(cls, value: str) -> str:
        value = value.strip().strip(".")
        if "@" in value:
            raise ValueError("field_path must be relative to its semantic record")
        return value

    @property
    def ontology_path(self) -> str:
        return self.semantic_type + (f".{self.field_path}" if self.field_path else "")

    @property
    def qualified_record_type(self) -> str:
        value = self.semantic_type
        if self.producer is not None:
            value += f"@{self.producer}"
            if self.channel is not None:
                value += f":{self.channel}"
        elif self.channel is not None:
            value += f"@*:{self.channel}"
        return value

    @property
    def is_taxon(self) -> bool:
        return self.ontology_path == "classification.best.taxon" or output_taxon_path(self.ontology_path)


class PredicateLiteral(PredicateModel):
    kind: Literal["literal"] = "literal"
    value: str | int | float | bool | tuple[StrictInt, ...]
    authored_literal: NonEmptyStr | None = None

    @model_validator(mode="after")
    def authored_unit_requires_number(self):
        if self.authored_literal is not None and not (
            type(self.value) is int or type(self.value) is float and math.isfinite(self.value)
        ):
            raise ValueError("an authored unit literal requires a finite canonical value")
        return self

    @model_serializer(mode="wrap")
    def serialize_literal(self, handler, info):
        data = handler(self)
        if self.authored_literal is None or (info.context or {}).get("canonical_predicate"):
            data.pop("authored_literal", None)
        return data

    @field_validator("value")
    @classmethod
    def canonical_code_set(cls, value):
        if isinstance(value, tuple) and (not value or value != tuple(sorted(set(value)))):
            raise ValueError("code tuples must be non-empty, sorted and duplicate-free")
        return value


def cone_separation_reference(reference: SemanticReference) -> bool:
    """Identify the local scalar fields produced by cone discovery."""
    return (reference.semantic_type == "summary" and reference.producer in (None, "alertissimo")
            and reference.field_path in {"separation.total", "separation.reference", "separation.method"})


class ElementReference(PredicateModel):
    """A path relative to the innermost count condition's element."""

    kind: Literal["element_reference"] = "element_reference"
    field_path: NonEmptyStr

    @field_validator("field_path")
    @classmethod
    def relative_path(cls, value: str) -> str:
        if "@" in value or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_{}-]*(?:\.[A-Za-z0-9_{}-]+)*", value):
            raise ValueError("element reference must be an unqualified relative path")
        return value


class AggregateOperand(PredicateModel):
    kind: Literal["aggregate"] = "aggregate"
    function: Literal["count", "min", "max"]
    reference: SemanticReference
    condition: "Predicate | None" = None
    combine: bool = False
    # Set by value quantifiers so a proven empty member set has no truth value.
    require_members: bool = False
    member_scope: Predicate | None = None

    @model_serializer(mode="wrap")
    def serialize_aggregate(self, handler):
        data = handler(self)
        if not self.combine:
            data.pop("combine", None)
        if not self.require_members:
            data.pop("require_members", None)
        if self.member_scope is None:
            data.pop("member_scope", None)
        return data

    @model_validator(mode="after")
    def count_condition_only(self):
        if (self.condition is not None or self.combine or self.require_members) and self.function != "count":
            raise ValueError("only count accepts an element condition")
        model = _collection_paths()
        path = self.reference.ontology_path
        boundaries = model.array_boundaries(path)
        if self.reference.semantic_type not in model.concrete_record_types:
            raise ValueError("aggregate must name a concrete record collection")
        if self.function == "count":
            if self.reference.field_path and (not boundaries or boundaries[-1] != path):
                raise ValueError("count reference must resolve to an array or record collection")
        elif not boundaries or boundaries[-1] == path or not model.is_scalar_path(path):
            raise ValueError("min/max reference must resolve to a scalar field inside an array element")
        return self


class Expression(PredicateModel):
    kind: Literal["expression"] = "expression"
    operator: Literal["plus", "minus", "times", "divide"]
    operands: Annotated[tuple["PredicateOperand", ...], Field(min_length=2)]
    epoch_difference: bool = False

    @model_validator(mode="after")
    def validate_epoch_difference(self):
        if self.epoch_difference and (
            self.operator != "minus" or len(self.operands) != 2
            or not all(isinstance(operand, SemanticReference) for operand in self.operands)
            and not all(isinstance(operand, ElementReference) for operand in self.operands)
        ):
            raise ValueError("an epoch difference subtracts two epoch references")
        return self


PredicateOperand: TypeAlias = Annotated[
    SemanticReference | ElementReference | PredicateLiteral | AggregateOperand | Expression,
    Field(discriminator="kind"),
]


class ComparisonPredicate(PredicateModel):
    kind: Literal["comparison"] = "comparison"
    operator: Literal["=", "!=", "<", "<=", ">", ">="]
    left: PredicateOperand
    right: PredicateOperand

    @model_validator(mode="after")
    def aggregate_numeric_comparison(self):
        for aggregate, other in ((self.left, self.right), (self.right, self.left)):
            if isinstance(aggregate, AggregateOperand) and not (
                isinstance(other, PredicateLiteral)
                and (type(other.value) is int or type(other.value) is float and math.isfinite(other.value))
            ):
                raise ValueError("an aggregate must be compared with a finite numeric literal")
        return self

    @model_validator(mode="after")
    def restrict_code_sets(self):
        for literal, reference in ((self.left, self.right), (self.right, self.left)):
            is_taxon = (isinstance(reference, SemanticReference) and reference.is_taxon
                        or isinstance(reference, ElementReference) and any(
                            output_taxon_path(noun + "." + reference.field_path)
                            for noun in ("classification", "crossmatch")))
            if isinstance(literal, PredicateLiteral):
                # Older saved counts used a scalar for best.taxon. Keep their shape
                # readable. Contextual validation checks the collection for tuples.
                element_best_taxon = isinstance(reference, ElementReference) and reference.field_path == "best.taxon"
                if isinstance(literal.value, tuple) and not ((is_taxon or element_best_taxon) and self.operator in {"=", "!="}):
                    raise ValueError("code tuples are only legal for taxon comparisons using = or !=")
                if is_taxon and (self.operator not in {"=", "!="} or not isinstance(literal.value, tuple)):
                    raise ValueError("taxon comparisons require = or != and resolved code tuples")
            elif is_taxon:
                raise ValueError("taxon comparisons require a resolved literal")
        return self


class ExistsPredicate(PredicateModel):
    kind: Literal["exists"] = "exists"
    reference: SemanticReference | ElementReference


class NotPredicate(PredicateModel):
    kind: Literal["not"] = "not"
    operand: "Predicate"


class BooleanPredicate(PredicateModel):
    kind: Literal["boolean"] = "boolean"
    operator: Literal["and", "or"]
    operands: tuple["Predicate", ...]

    @model_validator(mode="after")
    def require_multiple_operands(self) -> "BooleanPredicate":
        if len(self.operands) < 2:
            raise ValueError("boolean predicate requires at least two operands")
        return self


class QuantifierPredicate(PredicateModel):
    kind: Literal["quantifier"] = "quantifier"
    quantifier: Literal["any", "every"]
    parameter: Literal["band", "filter", "output"] | tuple[Literal["positive"], Literal["reference"]] | None = None
    subject: Subject | None = None
    values: tuple[NonEmptyStr, ...] | None = None
    operand: "Predicate"

    @model_serializer(mode="wrap")
    def serialize_quantifier(self, handler):
        data = handler(self)
        data.pop("parameter" if self.subject is not None else "subject", None)
        return data

    @model_validator(mode="after")
    def explicit_domain(self):
        if (self.parameter is None) == (self.subject is None):
            raise ValueError("quantifier must select a parameter or a subject")
        if self.subject is not None and (self.subject.grain != "measurement"
                                         or self.subject.element is not None or self.values is not None):
            raise ValueError("subject quantifier needs a measurement subject and takes no explicit domain")
        if isinstance(self.parameter, tuple) and self.values is not None:
            raise ValueError("contest quantifiers use delivered pairs and do not take an explicit domain")
        if self.values is not None and (not self.values or len(set(self.values)) != len(self.values)):
            raise ValueError("quantifier values must be nonempty and duplicate-free")
        return self


class TemporalRelation(PredicateModel):
    kind: Literal["temporal"] = "temporal"
    subject: Subject
    start: Bound | None = None
    end: Bound | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> TemporalRelation:
        if self.start is None and self.end is None:
            raise ValueError("a temporal relation needs at least one bound")
        if self.start is not None and self.end is not None:
            if self.start.anchor == self.end.anchor:
                reversed_bounds = self.start.offset > self.end.offset
            elif self.start.anchor.at is not None and self.end.anchor.at is not None:
                reversed_bounds = self.start.anchor.at - self.end.anchor.at > self.end.offset - self.start.offset
            else:
                reversed_bounds = False
            if reversed_bounds:
                raise ValueError("temporal start must be before or equal to end")
        return self


class SpatialRelation(PredicateModel):
    kind: Literal["spatial"] = "spatial"
    subject: Subject
    region: Region


class NativeQuery(PredicateModel):
    kind: Literal["native"] = "native"
    form: Literal["query", "topic"]
    text: NonEmptyStr
    source: Source


Predicate: TypeAlias = Annotated[
    ComparisonPredicate | BooleanPredicate | NotPredicate | ExistsPredicate | QuantifierPredicate
    | TemporalRelation | SpatialRelation | NativeQuery,
    Field(discriminator="kind"),
]

AggregateOperand.model_rebuild()
Expression.model_rebuild()
ComparisonPredicate.model_rebuild()
NotPredicate.model_rebuild()
BooleanPredicate.model_rebuild()
QuantifierPredicate.model_rebuild()


def predicate_children(node):
    """Yield immediate children of a predicate or operand."""
    if isinstance(node, (BooleanPredicate, Expression)):
        yield from node.operands
    elif isinstance(node, (QuantifierPredicate, NotPredicate)):
        yield node.operand
    elif isinstance(node, ComparisonPredicate):
        yield node.left
        yield node.right
    elif isinstance(node, AggregateOperand) and node.condition is not None:
        yield node.condition


def require_legacy_predicate(node):
    if isinstance(node, (TemporalRelation, SpatialRelation, NativeQuery, Expression)) or (
        isinstance(node, QuantifierPredicate) and node.subject is not None
    ):
        raise ValueError("operation predicates require IR version 46")
    for child in predicate_children(node):
        require_legacy_predicate(child)


def relation_subjects(node):
    if isinstance(node, TemporalRelation):
        yield node.subject
        for bound in (node.start, node.end):
            if bound is not None and bound.anchor.of is not None:
                yield bound.anchor.of
    elif isinstance(node, SpatialRelation):
        yield node.subject
        if isinstance(node.region, SkyMap):
            yield node.region.of
        elif isinstance(node.region, Cone) and isinstance(node.region.center, Subject):
            yield node.region.center


def _positive_references(predicate: Predicate | None) -> tuple[SemanticReference, ...]:
    if predicate is None:
        return ()
    if isinstance(predicate, ComparisonPredicate):
        return tuple(
            operand
            for operand in (predicate.left, predicate.right)
            if isinstance(operand, SemanticReference)
        )
    if isinstance(predicate, ExistsPredicate):
        return (predicate.reference,) if isinstance(predicate.reference, SemanticReference) else ()
    if isinstance(predicate, BooleanPredicate) and predicate.operator == "and":
        return tuple(
            reference
            for operand in predicate.operands
            for reference in _positive_references(operand)
        )
    if isinstance(predicate, NotPredicate):
        return ()
    return ()


def predicate_requires_reference(
    predicate: Predicate | None, requirement: SemanticReference
) -> bool:
    """Require a qualified reference positively, including conjunctions only."""
    for reference in _positive_references(predicate):
        if reference.semantic_type != requirement.semantic_type:
            continue
        if requirement.producer is not None and reference.producer != requirement.producer:
            continue
        if requirement.channel is not None and reference.channel != requirement.channel:
            continue
        return True
    return False


def and_predicates(predicates: list[Predicate] | tuple[Predicate, ...]) -> Predicate | None:
    """Conjoin predicates without manufacturing a one-child boolean node."""

    items = tuple(predicate for predicate in predicates if predicate is not None)
    if not items:
        return None
    if len(items) == 1:
        return items[0]
    return BooleanPredicate(operator="and", operands=items)


def iter_semantic_references(predicate: Predicate, _collection: SemanticReference | None = None):
    """Yield absolute material dependencies, including element-relative leaves."""
    def reference(value):
        if isinstance(value, SemanticReference):
            yield value
        elif isinstance(value, ElementReference) and _collection is not None:
            path = ".".join(p for p in (_collection.field_path, value.field_path) if p)
            yield _collection.model_copy(update={"field_path": path})
        elif isinstance(value, Expression):
            for child in value.operands:
                yield from reference(child)
        elif isinstance(value, AggregateOperand):
            yield value.reference
            if value.condition is not None:
                yield from iter_semantic_references(value.condition, value.reference)

    if isinstance(predicate, ComparisonPredicate):
        yield from reference(predicate.left)
        yield from reference(predicate.right)
    elif isinstance(predicate, ExistsPredicate):
        yield from reference(predicate.reference)
    elif isinstance(predicate, (NotPredicate, QuantifierPredicate)):
        yield from iter_semantic_references(predicate.operand, _collection)
    elif isinstance(predicate, BooleanPredicate):
        for operand in predicate.operands:
            yield from iter_semantic_references(operand, _collection)


def contains_collection_predicate(predicate) -> bool:
    if isinstance(predicate, (AggregateOperand, QuantifierPredicate, ElementReference)):
        return True
    if isinstance(predicate, ComparisonPredicate):
        return any(contains_collection_predicate(value) for value in (predicate.left, predicate.right))
    if isinstance(predicate, ExistsPredicate):
        return contains_collection_predicate(predicate.reference)
    if isinstance(predicate, NotPredicate):
        return contains_collection_predicate(predicate.operand)
    if isinstance(predicate, (BooleanPredicate, Expression)):
        return any(contains_collection_predicate(item) for item in predicate.operands)
    return False


def _iter_predicate_operands(predicate):
    if isinstance(predicate, AggregateOperand):
        yield predicate
        yield from _iter_predicate_operands(predicate.condition)
    elif isinstance(predicate, ComparisonPredicate):
        yield predicate
        yield from _iter_predicate_operands(predicate.left)
        yield from _iter_predicate_operands(predicate.right)
    elif isinstance(predicate, ExistsPredicate):
        yield from _iter_predicate_operands(predicate.reference)
    elif isinstance(predicate, (ElementReference, PredicateLiteral)):
        yield predicate
    elif isinstance(predicate, (NotPredicate, QuantifierPredicate)):
        if isinstance(predicate, QuantifierPredicate):
            yield predicate
        yield from _iter_predicate_operands(predicate.operand)
    elif isinstance(predicate, (BooleanPredicate, Expression)):
        for child in predicate.operands:
            yield from _iter_predicate_operands(child)


def iter_aggregate_operands(predicate):
    return (node for node in _iter_predicate_operands(predicate) if isinstance(node, AggregateOperand))


def iter_quantifiers(predicate):
    return (node for node in _iter_predicate_operands(predicate) if isinstance(node, QuantifierPredicate))


def uses_value_quantification(predicate) -> bool:
    return any(aggregate.combine for aggregate in iter_aggregate_operands(predicate)) or any(
        quantifier.parameter == "band" for quantifier in iter_quantifiers(predicate)
    )


def contains_unit_literal(predicate) -> bool:
    return any(isinstance(item, PredicateLiteral) and item.authored_literal is not None
               for item in _iter_predicate_operands(predicate))


def uses_extended_count_scope(predicate) -> bool:
    """Identify counts whose element paths or resolved taxa need the newer DSL."""
    for aggregate in iter_aggregate_operands(predicate):
        for node in _iter_predicate_operands(aggregate.condition):
            if isinstance(node, ElementReference) and node.field_path.split(".", 1)[0] in _collection_paths().record_types:
                return True
            if isinstance(node, ComparisonPredicate) and any(
                isinstance(ref, ElementReference) and ref.field_path == "best.taxon"
                and isinstance(literal, PredicateLiteral) and isinstance(literal.value, tuple)
                for ref, literal in ((node.left, node.right), (node.right, node.left))
            ):
                return True
    return False


def contains_container_reference(predicate) -> bool:
    return any(reference.field_path and not _collection_paths().is_scalar_path(
        reference.qualified_record_type + "." + reference.field_path
    ) for reference in iter_semantic_references(predicate))


def validate_collection_selectors(predicate, material):
    """Reject ambiguity using declared products, never observed array contents.

    Material entries are noun/producer/channel/origin and optionally the declared
    root arrays. Callers without mapping evidence retain conservative matching.
    """
    for aggregate in iter_aggregate_operands(predicate):
        ref = aggregate.reference
        if aggregate.combine and (ref.producer is None or ref.channel is None):
            continue
        if not ref.field_path:
            continue  # A record collection counts records, not pooled product arrays.
        matches = {}
        for entry in material:
            noun, producer, channel, origin = entry[:4]
            if len(entry) == 5 and ref.field_path.split(".", 1)[0] not in entry[4]:
                continue
            if (noun != ref.semantic_type or ref.producer is not None and ref.producer != producer
                or ref.channel is not None and ref.channel != channel):
                continue
            matches.setdefault(origin, set()).add((producer, channel))
        if any(len(products) > 1 for products in matches.values()):
            raise ValueError("ambiguous collection product; qualify the selector, e.g. lightcurve@ztf:fink.points")


def _collection_paths():
    from alertissimo.data_layer.semantic_model import semantic_paths
    path = Path(semantic_paths.ONTOLOGY_PATH).resolve()
    content = path.read_bytes()
    return _cached_collection_paths(path, hashlib.sha256(content).digest(), content)


@lru_cache(maxsize=8)
def _cached_collection_paths(path, digest, content):
    from alertissimo.data_layer.semantic_model import SemanticPathModel
    return SemanticPathModel.from_ontology(path, content=content)


def declared_band_domains(predicate, *, semantic_paths=None, origins=(), collection=None):
    """Resolve each reference's declared bands, never its populated values.

    Catalogue crossmatches use their producer's domain. Other products retain
    the candidate survey domain. One quantifier cannot merge incompatible
    producer domains; multi-survey programs resolve separately per candidate.
    """
    model = semantic_paths or _collection_paths()
    refs = tuple(ref for ref in iter_semantic_references(predicate, collection)
                 if "{band}" in ref.field_path or "{filter}" in ref.field_path) if predicate is not None else ()
    result = []
    for origin in tuple(origins) or model.parameter_origins("photometry.{band}") or ("",):
        domains = []
        for ref in refs:
            if ref.semantic_type == "crossmatch":
                domain = (model.parameter_domain("photometry.{band}", origin, producer=ref.producer)
                          if ref.producer is not None else None)
            else:
                domain = model.parameter_domain("photometry.{band}", origin)
            domains.append(domain)
        if not refs:
            domains.append(model.parameter_domain("photometry.{band}", origin))
        if any(domain is None for domain in domains):
            result.append(None)
        elif any(set(domain) != set(domains[0]) for domain in domains[1:]):
            raise ValueError("band quantifier references incompatible declared producer domains; qualify and quantify each product separately")
        else:
            result.append(domains[0])
    return tuple(result)


def validate_collection_predicate(predicate, *, semantic_paths=None, origins=(), require_photometric_bands=False):
    """Validate contextual collection invariants at DSL and canonical IR boundaries.

    New DSL requires nonempty band domains; saved IR retains empty-domain unknown
    semantics for receipt-only replay rather than acquiring a load refusal.
    """
    if not contains_collection_predicate(predicate):
        return
    model = semantic_paths or _collection_paths()
    required = ("parameter_scopes", "array_boundaries", "parameter_domain", "parameter_origins",
                "is_scalar_path", "is_valid_element_path", "concrete_record_types")
    if not all(hasattr(model, name) for name in required):
        raise ValueError("collection predicates require ontology array, scalar and parameter metadata")

    def path(reference):
        return reference.semantic_type + ("." + reference.field_path if reference.field_path else "")

    def parameters(value, bound):
        names = set(re.findall(r"\{([^{}]+)\}", value.replace("{filter}", "{band}")))
        if names - bound:
            raise ValueError(f"unbound ontology parameter(s): {', '.join(sorted(names - bound))}")
        declared = {name for _, name in model.parameter_scopes(value)}
        if names - declared:
            raise ValueError("parameter must occupy its declared ontology path scope")

    def visit(node, bound=frozenset(), collection=None):
        if isinstance(node, QuantifierPredicate):
            if node.subject is not None:
                visit(node.operand, bound, collection)
                return
            names = node.parameter if isinstance(node.parameter, tuple) else ("band" if node.parameter == "filter" else node.parameter,)
            if shadowed := bound.intersection(names):
                raise ValueError(f"quantifier parameter {sorted(shadowed)[0]!r} shadows an enclosing quantifier")
            refs = tuple(iter_semantic_references(node.operand, collection))
            if isinstance(node.parameter, tuple):
                relevant = [ref for ref in refs if any("{" + name + "}" in ref.field_path for name in names)]
                if not any(".{positive}.{reference}" in ref.field_path for ref in relevant):
                    raise ValueError("contest domain requires a path with both {positive} and {reference}")
                selectors = {(ref.qualified_record_type, ref.field_path.split(".{positive}", 1)[0]) for ref in relevant}
                if node.quantifier == "every" and (len(selectors) != 1 or any(ref.producer is None for ref in relevant)):
                    raise ValueError("`for every` over contests needs a single producer, for example `classification@snn:fink.contest…`")
                contest_paths = {"classification": "contest", "crossmatch": "classification.contest"}
                if len(selectors) != 1 or any(
                    ref.semantic_type not in contest_paths or not re.fullmatch(
                        re.escape(contest_paths[ref.semantic_type])
                        + r"\.\{positive\}\.(?:taxon|\{reference\}(?:\.(?:probability|score))?)",
                        ref.field_path,
                    ) for ref in relevant
                ):
                    raise ValueError("contest domain must bind one classification or matched-source contest selector")
                visit(node.operand, bound.union(names), collection)
                return
            relevant = tuple(ref for ref in refs if "{" + names[0] + "}" in ref.field_path.replace("{filter}", "{band}"))
            if node.parameter == "output" and not relevant:
                raise ValueError("output domain requires a bound classification assessment path")
            if node.parameter in {"band", "filter"}:
                if require_photometric_bands:
                    for ref in relevant:
                        if ref.semantic_type == "crossmatch" and ref.producer is not None:
                            for origin in tuple(origins) or model.parameter_origins("photometry.{band}") or ("",):
                                if model.parameter_domain("photometry.{band}", origin, producer=ref.producer) == ():
                                    raise ValueError(f"{ref.producer} declares no photometric bands")
                filter_domains = declared_band_domains(node.operand, semantic_paths=model,
                                                         origins=origins, collection=collection)
                if not filter_domains or any(domain is None for domain in filter_domains):
                    raise ValueError("band quantifier requires a declared domain for the referenced producer or candidate origin; qualify catalogue crossmatches by producer")
            for ref in relevant:
                scopes = {name for _, name in model.parameter_scopes(path(ref))}
                if ("band" if node.parameter == "filter" else node.parameter) not in scopes:
                    raise ValueError("quantifier parameter has no matching ontology path scope")
            if node.parameter == "output":
                selectors = {(r.semantic_type, r.producer, r.channel) for r in relevant}
                if len(selectors) != 1 or any(r.semantic_type != "classification" for r in relevant):
                    raise ValueError("output domain must bind one classification selector")
                if node.quantifier == "every" and any(r.producer is None for r in relevant):
                    raise ValueError("for every {output} requires a single producer-qualified classification selector")
            if node.values is not None:
                # Explicit restrictions require a finite authored domain. Runtime
                # classification outputs do not supply a static declared domain.
                domain_path = "photometry.{band}" if node.parameter in {"band", "filter"} else "classification.assessment.{output}"
                domain_origins = tuple(origins) or model.parameter_origins(domain_path)
                domains = (list(filter_domains) if node.parameter in {"band", "filter"} else
                           [model.parameter_domain(domain_path, origin) for origin in domain_origins])
                if not domains or any(domain is None for domain in domains):
                    raise ValueError(f"explicit {node.parameter} restriction requires a declared finite domain")
                if not origins:
                    domains = [set().union(*domains)]
                if any(set(node.values) - set(domain) for domain in domains):
                    raise ValueError("quantifier values must be members of the referenced producer or candidate origin's declared domain")
            visit(node.operand, bound.union(names), collection)
        elif isinstance(node, AggregateOperand):
            reference_path = path(node.reference)
            parameters(reference_path, bound)
            if node.reference.semantic_type not in model.concrete_record_types:
                raise ValueError("aggregate must name a concrete record collection")
            boundaries = model.array_boundaries(reference_path)
            if node.function == "count":
                if node.reference.field_path and (not boundaries or boundaries[-1] != reference_path):
                    raise ValueError("count reference must resolve to an array or record collection")
            elif not boundaries or boundaries[-1] == reference_path or not model.is_scalar_path(reference_path):
                raise ValueError("min/max reference must resolve to a scalar field inside an array element")
            if node.condition is not None:
                visit(node.condition, bound, node.reference)
        elif isinstance(node, ElementReference):
            if collection is None:
                raise ValueError("element reference is only valid inside a count condition")
            absolute = ".".join(p for p in (path(collection), node.field_path) if p)
            if any(output_taxon_path(noun + "." + node.field_path) for noun in ("classification", "crossmatch")) and not output_taxon_path(absolute):
                raise ValueError("output taxon comparisons require a classification or matched-source output")
            from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
            qualified_collection = collection.qualified_record_type + ("." + collection.field_path if collection.field_path else "")
            reject_renamed_output_path(qualified_collection + "." + node.field_path)
            parameters(absolute, bound)
            head = collection.qualified_record_type
            valid = (model.is_valid_element_path(qualified_collection, node.field_path)
                     if collection.field_path else model.is_valid((head if "@" in head else head + "@dsl") + "." + node.field_path))
            if not valid:
                raise ValueError("count conditions require paths relative to the current element")
        elif isinstance(node, SemanticReference):
            from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
            reject_renamed_output_path(node.qualified_record_type + "." + node.field_path)
            if collection is not None:
                raise ValueError("count conditions require element-relative references")
            parameters(path(node), bound)
        elif isinstance(node, ComparisonPredicate):
            for ref, literal in ((node.left, node.right), (node.right, node.left)):
                if (isinstance(ref, ElementReference) and ref.field_path == "best.taxon"
                        and isinstance(literal, PredicateLiteral) and isinstance(literal.value, tuple)
                        and (collection is None or collection.ontology_path != "classification")):
                    raise ValueError("best.taxon code tuples require a classification record collection")
            visit(node.left, bound, collection)
            visit(node.right, bound, collection)
        elif isinstance(node, ExistsPredicate):
            visit(node.reference, bound, collection)
        elif isinstance(node, NotPredicate):
            visit(node.operand, bound, collection)
        elif isinstance(node, (BooleanPredicate, Expression)):
            for child in node.operands:
                visit(child, bound, collection)

    visit(predicate)


__all__ = [
    "Expression", "NativeQuery", "SpatialRelation", "TemporalRelation",
    "AggregateOperand", "ElementReference", "QuantifierPredicate",
    "contains_collection_predicate", "contains_container_reference", "validate_collection_predicate",
    "iter_aggregate_operands", "validate_collection_selectors",
    "BooleanPredicate",
    "ComparisonPredicate",
    "ExistsPredicate",
    "NotPredicate",
    "Predicate",
    "PredicateLiteral",
    "PredicateModel",
    "PredicateOperand",
    "SemanticReference",
    "and_predicates",
    "iter_semantic_references",
    "predicate_requires_reference",
]


def conjuncts(predicate: Predicate | None) -> tuple[Predicate, ...]:
    """Return the conjuncts of a condition without distributing disjunctions."""
    if predicate is None:
        return ()
    if isinstance(predicate, BooleanPredicate) and predicate.operator == "and":
        return tuple(child for operand in predicate.operands for child in conjuncts(operand))
    return (predicate,)


def canonical_predicate(node):
    """Normalize Boolean order and nesting without changing evidence scopes."""
    import json

    if isinstance(node, BooleanPredicate):
        operands = []
        for operand in node.operands:
            child = canonical_predicate(operand)
            operands.extend(child.operands if isinstance(child, BooleanPredicate) and child.operator == node.operator
                            else (child,))
        ordered = {}
        for operand in operands:
            key = json.dumps(operand.model_dump(mode="json", context={"canonical_predicate": True}), sort_keys=True)
            ordered.setdefault(key, operand)
        if len(ordered) == 1:
            return next(iter(ordered.values()))
        return node.model_copy(update={"operands": tuple(ordered[key] for key in sorted(ordered))})
    if isinstance(node, (NotPredicate, QuantifierPredicate)):
        return node.model_copy(update={"operand": canonical_predicate(node.operand)})
    if isinstance(node, ComparisonPredicate):
        return node.model_copy(update={"left": canonical_predicate(node.left), "right": canonical_predicate(node.right)})
    if isinstance(node, AggregateOperand) and node.condition is not None:
        return node.model_copy(update={"condition": canonical_predicate(node.condition)})
    if isinstance(node, Expression):
        return node.model_copy(update={"operands": tuple(canonical_predicate(child) for child in node.operands)})
    return node


def measurement_interval(relation: TemporalRelation) -> Predicate:
    """Make an existential selection of otherwise unbound measurements explicit."""
    if relation.subject.grain == "measurement" and relation.subject.element is None:
        return QuantifierPredicate(quantifier="any", subject=relation.subject, operand=relation)
    return relation


def temporal_relation(node: Predicate) -> TemporalRelation | None:
    if isinstance(node, TemporalRelation):
        return node
    if isinstance(node, QuantifierPredicate) and node.subject is not None and isinstance(node.operand, TemporalRelation):
        return node.operand
    return None


def qualify_unscoped_references(node, noun: str, channel: str):
    """Qualify one family when its material is proven to come from one channel."""
    if isinstance(node, SemanticReference):
        return (node.model_copy(update={"channel": channel})
                if node.semantic_type == noun and node.channel is None else node)
    if isinstance(node, (BooleanPredicate, Expression)):
        return node.model_copy(update={"operands": tuple(
            qualify_unscoped_references(child, noun, channel) for child in node.operands
        )})
    if isinstance(node, (NotPredicate, QuantifierPredicate)):
        return node.model_copy(update={"operand": qualify_unscoped_references(node.operand, noun, channel)})
    if isinstance(node, ComparisonPredicate):
        return node.model_copy(update={field: qualify_unscoped_references(getattr(node, field), noun, channel)
                                       for field in ("left", "right")})
    if isinstance(node, (AggregateOperand, ExistsPredicate)):
        updates = {"reference": qualify_unscoped_references(node.reference, noun, channel)}
        if isinstance(node, AggregateOperand) and node.condition is not None:
            updates["condition"] = qualify_unscoped_references(node.condition, noun, channel)
        return node.model_copy(update=updates)
    return node
