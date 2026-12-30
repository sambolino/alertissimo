"""Static ontology validation for the declarative DSL surface."""

from __future__ import annotations

from alertissimo.orchestration.ir.steps import is_cone, retrieval_sources

from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD

from enum import Enum
from functools import lru_cache
import re
from typing import Protocol

from alertissimo.orchestration.ir.models import WorkflowIR

from pydantic import BaseModel, ConfigDict

from .expression import (
    Expression,
    ExpressionModel,
    ExpressionParseError,
    ReferenceExpression,
    iter_references,
    parse_expression,
)
from .fragment import fragment_surface_context
from .surface import (
    ConfirmClause,
    ExportClause,
    FilterClause,
    InsideClause,
    LatestClause,
    LookupCandidateSet,
    MonitorClause,
    NotifyClause,
    OrderByClause,
    RequirementClause,
    SurfaceScript,
    SurfaceFragment,
    WhereClause,
    WithinClause,
)


class ValidationSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class SurfaceValidationIssue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    severity: ValidationSeverity
    code: str
    message: str
    clause_index: int | None = None


class SurfaceValidationReport(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    issues: tuple[SurfaceValidationIssue, ...] = ()

    @property
    def errors(self) -> tuple[SurfaceValidationIssue, ...]:
        return tuple(
            issue
            for issue in self.issues
            if issue.severity is ValidationSeverity.ERROR
        )

    @property
    def warnings(self) -> tuple[SurfaceValidationIssue, ...]:
        return tuple(
            issue
            for issue in self.issues
            if issue.severity is ValidationSeverity.WARNING
        )

    @property
    def is_valid(self) -> bool:
        return not self.errors


class SemanticRecordReference(BaseModel):
    """One semantic record family explicitly referenced by an expression."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    noun: str
    producer: str | None = None
    channel: str | None = None


class _SemanticPaths(Protocol):
    record_types: frozenset[str]

    def is_valid(self, semantic_path: str) -> bool: ...

    def validate_fixed_bands(self, semantic_path: str, origins: tuple[str, ...]) -> None: ...


_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def _semantic_path_model() -> _SemanticPaths:
    from alertissimo.data_layer.semantic_model import SemanticPathModel

    return SemanticPathModel.from_ontology()


def _normalize_noun(token: str) -> str:
    return token.lower().replace("-", "_")


def resolve_record_type(
    product: str,
    record_types: frozenset[str],
) -> str | None:
    """Resolve one ontology record noun embedded in a user requirement phrase."""

    if "." in product:
        head = _normalize_noun(product.partition(".")[0].strip())
        if head in record_types:
            return head
    words = [_normalize_noun(token) for token in _WORD.findall(product)]
    matches: list[str] = []
    for start in range(len(words)):
        for stop in range(start + 1, min(len(words), start + 3) + 1):
            noun = "_".join(words[start:stop])
            if noun in record_types and noun not in matches:
                matches.append(noun)
    return matches[0] if len(matches) == 1 else None


def _reference_parts(root: str) -> tuple[str, str | None, str | None]:
    noun, at, qualifiers = root.partition("@")
    if not at:
        return noun, None, None
    producer, colon, channel = qualifiers.partition(":")
    return noun, producer or None, (channel or None) if colon else None


def resolve_expression_references(
    expression: Expression | str,
    record_types: frozenset[str],
    *,
    scoped_noun: str | None = None,
    scoped_producer: str | None = None,
    scoped_channel: str | None = None,
    semantic_paths=None,
) -> Expression:
    """Resolve syntactic references against ontology record scope.

    Fully qualified or record-rooted field references resolve absolutely.
    Unqualified references inside a WITH predicate resolve relative to that
    requirement's semantic record family and inherit its producer/channel
    qualifiers. A bare record noun in a comparison is deliberately *not*
    interpreted as a scalar or ``best`` value; bare record nouns resolve only
    under ``exists`` until an explicit semantic alias is defined.
    """

    parsed = parse_expression(expression) if isinstance(expression, str) else expression
    if semantic_paths is None:
        from alertissimo.orchestration.ir.predicates import _collection_paths
        semantic_paths = _collection_paths()

    def canonical(noun, parts):
        text = ".".join((noun, *parts))
        normalize = getattr(semantic_paths, "canonical_path", lambda value: value)
        return tuple(normalize(text).split(".")[1:])

    def resolve_reference(
        reference: ReferenceExpression,
        *,
        allow_bare_record: bool,
        element: ReferenceExpression | None = None,
    ) -> ReferenceExpression:
        root = _normalize_noun(reference.root)
        for index, part in enumerate(reference.path):
            field, marker, scope = part.partition("@")
            if not marker:
                continue
            from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_ARRAYS
            if (index != 0 or field not in LIGHTCURVE_DERIVATION_ARRAYS or root != "lightcurve"
                    or reference.channel != "alertissimo" or reference.producer not in (None, "composite", "photometry_v1")):
                raise ValueError("element qualifiers are only allowed on derived composite lightcurve points")
            origin, _, broker = scope.lower().partition(":")
            if origin not in {"ztf", "lsst"}:
                raise ValueError("a composite point qualifier must name its survey (ztf or lsst)")
            reference = reference.model_copy(update={
                "path": (field, *reference.path[1:]), "element_origin": origin, "element_broker": broker or None,
            })
        if element:
            if reference.producer is not None or reference.channel is not None:
                raise ValueError("count conditions require paths relative to the current element")
            parts = canonical(element.record_type or element.root,
                              (*element.path, reference.root, *reference.path))[len(element.path):]
            return reference.model_copy(update={"root": parts[0], "path": parts[1:], "record_type": None,
                                                "resolution": "unresolved"})
        if reference.record_type in record_types and reference.resolution != "unresolved":
            return reference.model_copy(update={"path": canonical(reference.record_type, reference.path)})
        absolute_evidence = bool(
            reference.path
            or reference.producer is not None
            or reference.channel is not None
            or allow_bare_record
        )
        if root in record_types and absolute_evidence:
            producer = reference.producer
            channel = reference.channel
            if scoped_noun == root:
                if channel is None:
                    producer = producer or scoped_producer
                channel = channel or scoped_channel
            return reference.model_copy(
                update={
                    "root": root,
                    "record_type": root,
                    "producer": producer,
                    "channel": channel,
                    "resolution": "absolute",
                    "path": canonical(root, reference.path),
                }
            )

        if reference.producer is not None or reference.channel is not None:
            return reference.model_copy(update={"root": root})

        if scoped_noun is not None:
            return reference.model_copy(
                update={
                    "root": root,
                    "record_type": scoped_noun,
                    "producer": scoped_producer,
                    "channel": scoped_channel,
                    "path": canonical(scoped_noun, (reference.root, *reference.path)),
                    "resolution": "scoped",
                }
            )

        return reference.model_copy(update={"root": root})

    def resolve_node(node: ExpressionModel, *, element: ReferenceExpression | None = None) -> ExpressionModel:
        from .expression import (
            AggregateExpression,
            ArithmeticExpression,
            LiteralExpression,
            UnitLiteralExpression,
            QuantifierExpression,
            ValueQuantifierExpression,
            BooleanExpression,
            ComparisonExpression,
            ExistsExpression,
            NotExpression,
            RelationExpression,
        )

        if isinstance(node, RelationExpression):
            return node
        if isinstance(node, AggregateExpression):
            collection = resolve_reference(node.reference, allow_bare_record=True)
            return node.model_copy(update={
                "reference": collection,
                "condition": (resolve_node(node.condition, element=collection)
                              if node.condition is not None else None),
            })
        if isinstance(node, ValueQuantifierExpression):
            if element is not None:
                raise ValueError("value quantifiers require an absolute collection outside an element scope")
            collection = (resolve_reference(node.collection, allow_bare_record=True)
                          if node.collection is not None else None)
            return node.model_copy(update={
                "collection": collection,
                "operand": resolve_node(node.operand, element=collection or element),
            })
        if isinstance(node, QuantifierExpression):
            return node.model_copy(update={"operand": resolve_node(node.operand, element=element)})
        if isinstance(node, ReferenceExpression):
            return resolve_reference(node, allow_bare_record=False, element=element)
        if isinstance(node, (LiteralExpression, UnitLiteralExpression)):
            return node
        if isinstance(node, ComparisonExpression):
            return node.model_copy(update={
                "left": resolve_node(node.left, element=element),
                "right": resolve_node(node.right, element=element),
            })
        if isinstance(node, (BooleanExpression, ArithmeticExpression)):
            return node.model_copy(
                update={
                    "operands": tuple(resolve_node(item, element=element) for item in node.operands)
                }
            )
        if isinstance(node, NotExpression):
            return node.model_copy(update={"operand": resolve_node(node.operand, element=element)})
        if isinstance(node, ExistsExpression):
            return node.model_copy(
                update={
                    "operand": resolve_reference(
                        node.operand,
                        allow_bare_record=True, element=element,
                    )
                }
            )
        raise TypeError(f"unsupported expression node: {type(node).__name__}")

    resolved = resolve_node(parsed)
    return resolved  # type: ignore[return-value]


def extract_semantic_record_references(
    expression: Expression | str,
    record_types: frozenset[str],
    *,
    scoped_noun: str | None = None,
    scoped_producer: str | None = None,
    scoped_channel: str | None = None,
) -> tuple[SemanticRecordReference, ...]:
    """Extract resolved record-family dependencies from one formal expression."""

    resolved = resolve_expression_references(
        expression,
        record_types,
        scoped_noun=scoped_noun,
        scoped_producer=scoped_producer,
        scoped_channel=scoped_channel,
    )
    refs: list[SemanticRecordReference] = []
    seen: set[tuple[str, str | None, str | None]] = set()
    for reference in iter_references(resolved):
        if reference.record_type is None:
            continue
        key = (
            reference.record_type,
            reference.producer,
            reference.channel,
        )
        if key in seen:
            continue
        seen.add(key)
        refs.append(
            SemanticRecordReference(
                noun=reference.record_type,
                producer=reference.producer,
                channel=reference.channel,
            )
        )
    return tuple(refs)


def resolve_order_reference(expression, surface, semantic_paths, *, base_workflow=None):
    """Resolve one scalar in the final material scope; never choose a broker."""
    from alertissimo.orchestration.results import ResultOrderSpec
    from alertissimo.orchestration.ir.steps import RetrievePopulationStep, EnrichStep
    from alertissimo.orchestration.ir.predicates import cone_separation_reference

    key = ResultOrderSpec(expression=expression)
    reference = key.reference
    if reference.set_name is not None:
        raise ValueError("set-qualified ordering requires a named population or pair")
    if reference.channel is not None and reference.producer is None:
        _validate_fixed_bands(semantic_paths, key.expression, surface.candidates.origins)
        return key.expression  # Preserve the authored channel-only selector.
    material = set()
    cone_field = cone_separation_reference(reference)
    if cone_field:
        if any(isinstance(clause, InsideClause) for clause in surface.clauses):
            material.update(("alertissimo", broker, origin) for origin in surface.candidates.origins
                            for broker in surface.candidates.effective_brokers)
        for step in base_workflow.steps if base_workflow is not None else ():
            if is_cone(step):
                material.update(("alertissimo", source.broker, source.origin) for source in retrieval_sources(step))
    for origin in surface.candidates.origins:
        if reference.semantic_type == "summary" and not cone_field:
            material.update((origin, broker, origin)
                            for broker in surface.candidates.effective_brokers or (None,))
    for clause in surface.clauses:
        if not isinstance(clause, RequirementClause):
            continue
        if clause.product == "lightcurve" and clause.method is not None:
            continue  # Derived references keep their explicit producer qualifier.
        for req in clause.broker_requirements():
            if resolve_record_type(req.product, semantic_paths.record_types) != reference.semantic_type:
                continue
            for origin in surface.candidates.origins:
                for broker in ((req.via,) if req.via else surface.candidates.effective_brokers or (None,)):
                    if reference.semantic_type == "classification" and req.source is None and broker:
                        from alertissimo.data_layer.runtime.classification_headline import load_policy
                        producers = ("headline", *(item["producer"] for item in load_policy(broker, origin)["classifiers"]))
                    else:
                        producers = (req.source or origin,)
                    material.update((producer, broker, origin) for producer in producers)
    for step in base_workflow.steps if base_workflow is not None else ():
        noun = ("summary" if isinstance(step, RetrievePopulationStep)
                else step.op.removeprefix("get_") if isinstance(step, EnrichStep) else None)
        if noun != reference.semantic_type or cone_field:
            continue
        for source in retrieval_sources(step):
            for origin in ((source.origin,) if source.origin else surface.candidates.origins):
                material.add((getattr(step, "classifier", None) or origin, source.broker, origin))
    matches = {(producer, channel, origin) for producer, channel, origin in material
               if (reference.producer is None or reference.producer == producer)
               and (reference.channel is None or reference.channel == channel)}
    if any(len({(producer, channel) for producer, channel, survey in matches if survey == origin}) > 1
           for origin in surface.candidates.origins):
        raise ValueError(f"ambiguous order by reference {expression!r}; qualify the record producer and broker")
    products = {(producer, channel) for producer, channel, _ in matches}
    if len(products) == 1:
        producer, channel = next(iter(products))
        reference = reference.model_copy(update={"producer": reference.producer or producer,
                                                 "channel": reference.channel or channel})
    path = reference.qualified_record_type + "." + reference.field_path
    _validate_fixed_bands(semantic_paths, path, surface.candidates.origins)
    return path


def _validate_fixed_bands(model: _SemanticPaths, path: str, origins: tuple[str, ...]) -> None:
    validate = getattr(model, "validate_fixed_bands", None)
    if validate is not None:
        validate(path, origins)


def _reference_display(reference: ReferenceExpression) -> str:
    if reference.resolution == "scoped":
        return reference.field_path
    root = reference.record_type or reference.root
    if reference.channel is not None:
        root += f"@{reference.producer or '*'}:{reference.channel}"
    elif reference.producer is not None:
        root += f"@{reference.producer}"
    return root + (f".{reference.field_path}" if reference.field_path else "")


# Only inspect slash-bearing would-be reference tokens after an expression syntax error.
_SLASH_REFERENCE = re.compile(r"[A-Za-z0-9_@:.{}-]+/[A-Za-z0-9_/-]+")


def _summary_feature_names(container, origins, brokers, producer=None):
    from alertissimo.data_layer.semantic_model.semantic_paths import SUMMARY_FEATURE_CONTAINER
    if not SUMMARY_FEATURE_CONTAINER.fullmatch(container):
        return set()
    from alertissimo.data_layer.paths import PROVIDERS_ROOT
    from alertissimo.data_layer.runtime.mapping_schema import _load_yaml
    return {
        name
        for origin in origins if producer in (None, "*", origin)
        for broker in brokers
        if re.fullmatch(r"[A-Za-z0-9_-]+", broker) and re.fullmatch(r"[A-Za-z0-9_-]+", origin)
        if (path := PROVIDERS_ROOT / broker / origin / "feature_names.yaml").is_file()
        for name in _load_yaml(path)["names"].get(container, ())
    }


def _feature_name_hint(container, supplied, origins, brokers, producer=None, *, slash=False):
    from alertissimo.data_layer.runtime.terminal_values import terminal_identifier
    native = _summary_feature_names(container, origins, brokers, producer)
    if slash and supplied not in native:
        return None
    candidates = {terminal_identifier(name) for name in native}
    normalized = terminal_identifier(supplied)
    if normalized is None or supplied in candidates:
        return None
    options = {name for name in candidates if name is not None and name.casefold() == normalized.casefold()}
    if len(options) == 1:
        problem = "has native punctuation" if slash else "is case-sensitive"
        return f"feature name {supplied!r} {problem}; did you mean {options.pop()!r}?"
    return None


def _slash_feature_hint(expression, model, *, offset, origins, brokers, scoped_noun, scoped_producer, scoped_channel):
    # Parse a single sanitized token to recover its qualifiers, leaving the
    # actual expression and its original error intact.
    for match in _SLASH_REFERENCE.finditer(expression):
        prefix, separator, name = match.group().rpartition(".")
        if not (match.start() <= offset < match.end() and separator and prefix.endswith("feature")):
            continue
        from alertissimo.data_layer.runtime.terminal_values import terminal_identifier
        canonical = terminal_identifier(name)
        try:
            resolved = resolve_expression_references(
                f"exists {prefix}.{canonical}", model.record_types, scoped_noun=scoped_noun,
                scoped_producer=scoped_producer, scoped_channel=scoped_channel, semantic_paths=model,
            )
        except ValueError:
            continue
        for ref in iter_references(resolved):
            if ref.record_type == "summary":
                hint = _feature_name_hint(
                    ".".join(ref.path[:-1]), name, origins,
                    (ref.channel,) if ref.channel else brokers, ref.producer, slash=True,
                )
                if hint:
                    return hint
    return None


def _condition_delivery(surface, base_workflow, model, graph):
    """Check declared availability before the planner proves physical routes."""
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    from alertissimo.orchestration.ir.steps import (
        RetrievePopulationStep,
        RetrieveLightcurveStep,
        DeriveLightcurveStep,
        ClassifyStep,
        DeriveColorColorStep,
        DeriveColorMagnitudeStep,
    )
    from alertissimo.orchestration.ir.predicates import ExistsPredicate
    from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_ARRAYS
    from alertissimo.orchestration.ir.predicates import cone_separation_reference
    from alertissimo.orchestration.validation import _crossmatch_catalog_relation, predicate_material_gaps
    from .surface import ConfirmClause, MatchClause

    origins = surface.candidates.origins
    authored_brokers = surface.candidates.effective_brokers
    prefix = base_workflow.steps if base_workflow else ()
    initial_end = next(
        (index for index, clause in enumerate(surface.clauses) if isinstance(clause, FilterClause)),
        len(surface.clauses),
    )

    @lru_cache(maxsize=1)
    def delivery_sources():
        capabilities = graph if graph is not None else build_capability_graph()
        endpoints = {(item.origin, item.broker, item.endpoint): item for item in capabilities.endpoint_capabilities}
        registered = {(origin, broker) for origin, broker, _ in endpoints}
        candidates = {(origin, broker) for origin, broker in registered
                      if origin in origins and (not authored_brokers or broker in authored_brokers)}
        pairs = candidates | {(source.origin, source.broker) for step in prefix for source in retrieval_sources(step)}
        for clause in surface.clauses:
            if isinstance(clause, RequirementClause):
                pairs.update((origin, req.via) for req in clause.broker_requirements() if req.via for origin in origins)
            elif isinstance(clause, ConfirmClause):
                pairs.update((origin, broker) for origin in origins for broker in clause.brokers)
            elif isinstance(clause, MatchClause) and clause.counterpart_origin:
                brokers = (clause.via,) if clause.via else {broker for _, broker in candidates}
                pairs.update((clause.counterpart_origin, broker) for broker in brokers)
        return capabilities, endpoints, registered, candidates, pairs

    @lru_cache(maxsize=None)
    def derived_material(stop):
        _, _, registered, candidates, _ = delivery_sources()
        clauses = surface.clauses[:stop]
        cones = {(source.origin, source.broker) for step in prefix if is_cone(step)
                 for source in retrieval_sources(step)}
        if any(isinstance(clause, InsideClause) for clause in clauses):
            cones.update(candidates)
        products = set()
        for step in prefix:
            if isinstance(step, DeriveLightcurveStep):
                products.add(("lightcurve", step.method))
            if isinstance(step, (DeriveColorMagnitudeStep, DeriveColorColorStep, ClassifyStep)):
                noun = "classification" if isinstance(step, ClassifyStep) else step.op
                products.add((noun, step.method))
        for clause in clauses:
            if isinstance(clause, RequirementClause) and clause.kind == "derive":
                noun = resolve_record_type(clause.product, model.record_types)
                method = clause.method or (LIGHTCURVE_DERIVATION_METHOD if noun == "lightcurve" else "nearest_v1")
                products.add((noun, method))
        return cones & registered, products

    @lru_cache(maxsize=None)
    def delivers_catalog(origin, broker, endpoint, producer):
        capabilities, endpoints, _, _, _ = delivery_sources()
        declared_endpoint = endpoints.get((origin, broker, endpoint))
        return (declared_endpoint is not None
                and _crossmatch_catalog_relation(capabilities, declared_endpoint, producer) == "exact")

    def check(reference, index, *, scoped_brokers=()):
        capabilities, _, registered, _, pairs = delivery_sources()
        if set(origins) - {origin for origin, _ in registered}:
            return None  # Candidate capability validation owns unsupported surveys.
        # A named channel is an explicit source constraint. Unqualified paths
        # use the program's pairs (or the inline requirement's broker list).
        if reference.channel:
            available_origins = set(origins) | {origin for origin, _ in pairs if origin}
            pairs = {(origin, reference.channel) for origin in available_origins}
        elif scoped_brokers:
            pairs = {(origin, broker) for origin in origins for broker in scoped_brokers}
        if not pairs:
            return None  # Candidate capability validation owns unknown brokers.

        clause = surface.clauses[index]
        stop = index + 1
        if isinstance(clause, WhereClause):
            stop = initial_end
        elif isinstance(clause, OrderByClause):
            stop = len(surface.clauses)
        cones, _ = derived_material(stop)
        _, lightcurves = derived_material(index + 1)
        if cone_separation_reference(reference) and cones & pairs:
            return None
        if reference.channel in (None, "alertissimo") and any(
            noun == reference.semantic_type and reference.producer in (None, method)
            and (method != "composite" or reference.field_path.split(".")[0] in {"", "points", "forced_photometry_points"})
            for noun, method in lightcurves
        ):
            return None
        if reference.channel == "alertissimo":
            return SurfaceValidationIssue(
                severity=ValidationSeverity.ERROR, code="condition_requires_derivation", clause_index=index,
                message=f"add a derive {reference.semantic_type.replace('_', '-')} clause before this condition",
            )

        def fields():
            for origin, broker in pairs:
                for field in capabilities.fields_for_source(origin, broker, reference.semantic_type):
                    producer = field.semantic_record_type.partition("@")[2].partition(":")[0]
                    if (reference.semantic_type == "crossmatch" and reference.producer is not None
                            and producer.startswith("{") and producer.endswith("}")
                            and not delivers_catalog(origin, broker, field.endpoint, reference.producer)):
                        continue
                    yield field

        if not predicate_material_gaps(ExistsPredicate(reference=reference), tuple(fields()), broker=""):
            return None
        checked = ", ".join(sorted({broker for _, broker in pairs if broker}))
        path = reference.qualified_record_type + ("." + reference.field_path if reference.field_path else "")
        return SurfaceValidationIssue(
            severity=ValidationSeverity.ERROR, code="undeliverable_condition_path", clause_index=index,
            message=f"condition path {path!r} is not delivered by the brokers in scope ({checked})",
        )

    return check


def _validate_expression_paths(
    expression: str,
    model: _SemanticPaths,
    *,
    clause_index: int,
    code: str,
    scoped_noun: str | None = None,
    scoped_producer: str | None = None,
    scoped_channel: str | None = None,
    origins: tuple[str, ...] = (),
    brokers: tuple[str, ...] = (),
    scoped_brokers: tuple[str, ...] = (),
    delivery=None,
) -> list[SurfaceValidationIssue]:
    from .expression import contains_collection_expression, contains_quantity_expression
    from .predicate_lowering import ArithmeticOperandError, UnitLiteralError, lower_expression_predicate

    try:
        resolved = resolve_expression_references(
            expression,
            model.record_types,
            scoped_noun=scoped_noun,
            scoped_producer=scoped_producer,
            scoped_channel=scoped_channel,
            semantic_paths=model,
        )
        if contains_collection_expression(resolved) or contains_quantity_expression(resolved):
            lower_expression_predicate(
                resolved, model.record_types, semantic_paths=model, origins=origins,
                scoped_noun=scoped_noun, scoped_producer=scoped_producer,
                scoped_channel=scoped_channel,
            )
    except ValueError as exc:
        return [
            SurfaceValidationIssue(
                severity=ValidationSeverity.ERROR,
                code=("invalid_expression_syntax" if isinstance(exc, ExpressionParseError)
                      else "invalid_unit_literal" if isinstance(exc, UnitLiteralError)
                      else "invalid_arithmetic" if isinstance(exc, ArithmeticOperandError)
                      else "invalid_collection_expression"),
                message=str(exc),
                clause_index=clause_index,
            )
        ]

    issues: list[SurfaceValidationIssue] = []
    for reference in iter_references(resolved):
        if reference.record_type in getattr(model, "abstract_record_types", ()):
            issues.append(SurfaceValidationIssue(
                severity=ValidationSeverity.ERROR,
                code=code,
                message="abstract families are retrieval requirements; predicates must name a concrete record type",
                clause_index=clause_index,
            ))
            continue
        if (
            reference.record_type is None
            and (reference.producer is not None or reference.channel is not None)
        ):
            issues.append(
                SurfaceValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    code=code,
                    message=(
                        "expression references an unknown ontology record type: "
                        f"{_reference_display(reference)!r}"
                    ),
                    clause_index=clause_index,
                )
            )
            continue
        if reference.record_type is None or not reference.path:
            continue
        from alertissimo.data_layer.semantic_model.semantic_paths import reject_renamed_output_path
        head = reference.record_type
        if reference.producer is not None or reference.channel is not None:
            head += "@" + (reference.producer or "*") + (":" + reference.channel if reference.channel else "")
        field = ".".join(reference.path)
        try:
            reject_renamed_output_path(head + "." + field)
            _validate_fixed_bands(model, head + "." + field, origins)
        except ValueError as exc:
            issues.append(SurfaceValidationIssue(severity=ValidationSeverity.ERROR, code=code,
                                                 message=str(exc), clause_index=clause_index))
            continue
        semantic_path = (head if "@" in head else head + "@dsl") + "." + field
        if not model.is_valid(semantic_path):
            issues.append(
                SurfaceValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    code=code,
                    message=(
                        "condition path is not valid in the ontology: "
                        f"{_reference_display(reference)!r}"
                    ),
                    clause_index=clause_index,
                )
            )
        elif reference.record_type == "summary":
            hint = _feature_name_hint(
                ".".join(reference.path[:-1]), reference.path[-1], origins,
                (reference.channel,) if reference.channel else brokers, reference.producer,
            )
            if hint:
                issues.append(SurfaceValidationIssue(
                    severity=ValidationSeverity.WARNING, code="feature_spelling_hint",
                    message=hint, clause_index=clause_index,
                ))
        elif (reference.record_type == "classification" and reference.producer and reference.channel
              and len(reference.path) >= 2 and reference.path[0] == "assessment"
              and not reference.path[1].startswith("{")):
            from alertissimo.data_layer.paths import PROVIDERS_ROOT
            from alertissimo.data_layer.runtime.classification_headline import load_policy
            from alertissimo.data_layer.runtime.record_builder import _semantic_identifier
            output = reference.path[1]
            labels = set()
            for origin in origins:
                if not (PROVIDERS_ROOT / reference.channel / origin / "classifiers.yaml").is_file():
                    continue
                for method in load_policy(reference.channel, origin)["classifiers"]:
                    if method["producer"] == reference.producer:
                        labels.update(_semantic_identifier(row["label"], preserve_case=True)
                                      for row in method["vocabulary"] if "codes" in row)
            suggestions = {label for label in labels if label != output and label.casefold() == output.casefold()}
            if output not in labels and len(suggestions) == 1:
                issues.append(SurfaceValidationIssue(
                    severity=ValidationSeverity.WARNING, code="output_spelling_hint", clause_index=clause_index,
                    message=f"output {output!r} is case-sensitive; did you mean {next(iter(suggestions))!r}?",
                ))
    if delivery is not None and not any(issue.severity == ValidationSeverity.ERROR for issue in issues):
        from alertissimo.orchestration.ir.predicates import SemanticReference
        seen = set()
        scalar = tuple(iter_references(resolved, include_collections=False))
        derived_collections = (ref for ref in iter_references(resolved) if ref.channel == "alertissimo")
        for ref in (*scalar, *derived_collections):
            if ref.record_type is None:
                continue
            reference = SemanticReference(semantic_type=ref.record_type, field_path=ref.field_path,
                                          producer=ref.producer, channel=ref.channel)
            key = reference.qualified_record_type, reference.field_path
            if key not in seen:
                seen.add(key)
                if issue := delivery(reference, clause_index, scoped_brokers=scoped_brokers):
                    issues.append(issue)
    return issues


def _delivery_issues(surface: SurfaceScript):
    """Validate authored source and delivery relationships before capability checks."""
    from email.headerregistry import Address
    from email.errors import HeaderParseError
    from alertissimo.data_layer.runtime.serialization import EXPORT_FORMATS
    from alertissimo.orchestration.ir.operations import Source
    from alertissimo.orchestration.validation import provider_selection_issue

    def issue(code, message, index=None):
        return SurfaceValidationIssue(severity=ValidationSeverity.ERROR, code=code,
                                      message=message, clause_index=index)

    event_population = surface.candidates.kind == "events" or getattr(surface.candidates, "target_kind", None) == "event"
    is_lvk = "lvk" in surface.candidates.origins
    if event_population and (surface.candidates.origins != ("lvk",) or surface.candidates.effective_brokers != ("gcn",)):
        yield issue("invalid_event_source", "events require from lvk via gcn")
    if is_lvk and not event_population:
        yield issue("event_noun_required", "use events for the LVK population")

    selection = surface.provider_selection
    if selection is not None:
        sources = tuple(Source(origin=origin, broker=broker) for origin in surface.candidates.origins
                        for broker in ((selection.broker,) if selection.broker
                                       else surface.candidates.effective_brokers or (None,)))
        reason = provider_selection_issue(selection.kind, sources)
        if selection.broker and selection.broker not in surface.candidates.effective_brokers:
            reason = f"native or topic broker {selection.broker!r} must be named in the set's via"
        if reason:
            yield issue("unsupported_provider_selection", reason)

    monitors = [(index, clause) for index, clause in enumerate(surface.clauses)
                if isinstance(clause, MonitorClause)]
    if monitors:
        index, monitor = monitors[0]
        if len(monitors) > 1:
            yield issue("duplicate_monitor", "a program can have only one monitor clause", monitors[1][0])
        if event_population and monitor.mode == "live":
            yield issue("live_events_deferred", "monitor live on events requires GCN Kafka credentials and is deferred until after the freeze", index)
        elif monitor.mode == "live" and (selection is None or selection.kind != "topic"):
            yield issue("live_requires_topic", "monitor live requires where topic", index)
        if isinstance(surface.candidates, LookupCandidateSet) and surface.candidates.target_kind not in {"object", "event"}:
            yield issue("monitor_requires_objects", "monitor batch watches objects; supply object IDs", index)
        for position, clause in enumerate(surface.clauses):
            if isinstance(clause, LatestClause):
                yield issue("monitor_incompatible_latest", "latest cannot be used with monitor", position)
            if isinstance(clause, WithinClause) and clause.mode in {"first", "last"} and clause.duration is None:
                yield issue("monitor_incompatible_window",
                            "absolute first within and last within windows cannot be used with monitor", position)

    for index, clause in enumerate(surface.clauses):
        if isinstance(clause, WithinClause) and clause.duration is None:
            from .lowering import _within_bounds

            try:
                start, end = _within_bounds(clause)
            except ValueError:
                continue  # Lowering diagnoses malformed timestamps.
            if start.anchor.at > end.anchor.at:
                yield issue("invalid_time_window", "the window starts after it ends", index)
        elif isinstance(clause, FilterClause) and clause.provider_selection is not None:
            if clause.provider_selection.broker is None and len(set(surface.candidates.effective_brokers)) > 1:
                yield issue("ambiguous_native_broker", 'name the broker: `native via lasair "…"`', index)
        elif isinstance(clause, ExportClause):
            if clause.format not in EXPORT_FORMATS:
                yield issue("unknown_export_format", f"export format must be one of {', '.join(EXPORT_FORMATS)}", index)
            if clause.path is not None and (not clause.path.strip() or "\0" in clause.path):
                yield issue("invalid_export_path", "export to requires a non-empty file path", index)
        elif isinstance(clause, NotifyClause) and clause.email is not None:
            try:
                address = Address(addr_spec=clause.email)
            except (ValueError, IndexError, HeaderParseError):
                address = None
            if address is None or not address.username or not address.domain:
                yield issue("invalid_notification_recipient", 'notify email requires me or a quoted email address', index)


def validate_surface_semantics(
    surface: SurfaceScript,
    *,
    semantic_paths: _SemanticPaths | None = None,
    base_workflow: WorkflowIR | None = None,
    graph=None,
) -> SurfaceValidationReport:
    """Validate ontology-grounded intent and field delivery in the declared scope.

    This stage deliberately does not reject unknown origins, brokers, algorithms,
    external counterpart streams, or ranking methods. Those belong to capability
    validation and lowering. Predicate syntax is formalized independently in
    ``expression.lark`` and semantic references are resolved structurally rather
    than extracted with regular expressions.
    """

    model = semantic_paths or _semantic_path_model()
    from .named import is_named_program, validate_named
    if is_named_program(surface):
        return validate_named(surface, model, graph)
    issues: list[SurfaceValidationIssue] = list(_delivery_issues(surface))
    delivery = _condition_delivery(surface, base_workflow, model, graph)

    for index, clause in enumerate(surface.clauses):
        if isinstance(clause, RequirementClause) and clause.kind == "derive":
            from .lowering import SurfaceLoweringError, _lower_derivation

            noun = resolve_record_type(clause.product, model.record_types)
            try:
                if clause.predicates or clause.provider_selection:
                    raise SurfaceLoweringError("use filter after derive", code="invalid_derivation")
                _lower_derivation(clause, noun, index)
            except SurfaceLoweringError as error:
                issues.append(SurfaceValidationIssue(severity=ValidationSeverity.ERROR,
                    code=error.code, message=error.message, clause_index=index))
            continue
        if isinstance(clause, RequirementClause):
            noun = resolve_record_type(clause.product, model.record_types)
            if noun is None:
                issues.append(
                    SurfaceValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        code="unknown_requirement_product",
                        message=(
                            "requirement does not resolve to exactly one ontology "
                            f"record type: {clause.product!r}"
                        ),
                        clause_index=index,
                    )
                )
            else:
                from alertissimo.data_layer.semantic_model.semantic_paths import renamed_output_path
                if noun == "crossmatch" and clause.source and "." not in clause.product:
                    replacement = renamed_output_path(f"crossmatch@{clause.source.lower()}")
                    if replacement:
                        issues.append(SurfaceValidationIssue(
                            severity=ValidationSeverity.ERROR, code="renamed_output",
                            message=f"crossmatch producer {clause.source!r} was renamed to {replacement.partition('@')[2]!r}",
                            clause_index=index,
                        ))
                if "." in clause.product:
                    normalized = _normalize_noun(clause.product.split(".", 1)[0])
                    component = clause.product.split(".", 1)[1]
                    broker = clause.via or (surface.candidates.effective_brokers[0]
                                             if len(surface.candidates.effective_brokers) == 1 else None)
                    head = noun
                    if clause.source is not None or broker is not None:
                        head += "@" + (clause.source or "*") + (":" + broker if broker else "")
                    full_path = head + "." + component
                    replacement = renamed_output_path(full_path)
                    try:
                        _validate_fixed_bands(model, full_path, surface.candidates.origins)
                    except ValueError as error:
                        issues.append(SurfaceValidationIssue(
                            severity=ValidationSeverity.ERROR, code="invalid_requirement_band",
                            message=str(error), clause_index=index,
                        ))
                    if replacement:
                        issues.append(SurfaceValidationIssue(
                            severity=ValidationSeverity.ERROR, code="unknown_requirement_component",
                            message=f"ontology component {clause.product!r} was renamed to {replacement!r}", clause_index=index,
                        ))
                    elif normalized != noun or not model.is_valid((head if "@" in head else head + "@dsl") + "." + component):
                        issues.append(SurfaceValidationIssue(
                            severity=ValidationSeverity.ERROR, code="unknown_requirement_component",
                            message=f"unknown ontology component {clause.product!r}", clause_index=index,
                        ))
                    elif noun == "summary":
                        container, _, name = component.rpartition(".")
                        hint = _feature_name_hint(
                            container, name, surface.candidates.origins,
                            (broker,) if broker else surface.candidates.effective_brokers, clause.source,
                        )
                        if hint:
                            issues.append(SurfaceValidationIssue(
                                severity=ValidationSeverity.WARNING, code="feature_spelling_hint",
                                message=hint, clause_index=index,
                            ))
                for predicate in clause.predicates:
                    issues.extend(
                        _validate_expression_paths(
                            predicate,
                            model,
                            clause_index=index,
                            code="invalid_requirement_predicate_path",
                            scoped_noun=noun,
                            origins=surface.candidates.origins,
                            brokers=clause.brokers or surface.candidates.effective_brokers,
                            scoped_producer=clause.source,
                            delivery=delivery, scoped_brokers=clause.brokers,
                            scoped_channel=(
                                None if clause.brokers else clause.via or surface.candidates.broker
                            ),
                        )
                    )

        if isinstance(clause, OrderByClause):
            try:
                from alertissimo.orchestration.results import ResultViewSpec, ResultOrderSpec
                view = ResultViewSpec(order_by=tuple(ResultOrderSpec(
                    expression=resolve_order_reference(key.expression, surface, model, base_workflow=base_workflow),
                    direction=key.direction,
                ) for key in clause.keys))
            except ValueError as error:
                issues.append(SurfaceValidationIssue(
                    severity=ValidationSeverity.ERROR, code="invalid_order_path",
                    message=str(error), clause_index=index,
                ))
            else:
                for key in view.order_by:
                    if issue := delivery(key.reference, index):
                        issues.append(issue)

        if isinstance(clause, (WhereClause, FilterClause, LatestClause, ConfirmClause)) and clause.condition:
            issues.extend(
                _validate_expression_paths(
                    clause.condition,
                    model,
                    clause_index=index,
                    code="invalid_condition_path",
                    origins=surface.candidates.origins,
                    brokers=surface.candidates.effective_brokers,
                    delivery=delivery,
                )
            )

    return SurfaceValidationReport(issues=tuple(issues))


def validate_surface_fragment_semantics(
    fragment: SurfaceFragment,
    base_workflow: WorkflowIR,
    *,
    semantic_paths: _SemanticPaths | None = None,
    graph=None,
) -> SurfaceValidationReport:
    """Validate fragment ontology references using context derived only from IR."""

    from .named import lower_pair_fragment, pair_context
    if pair_context(base_workflow) is not None:
        from .lowering import SurfaceLoweringError
        try:
            lower_pair_fragment(fragment, base_workflow, semantic_paths or _semantic_path_model(), graph)
        except SurfaceLoweringError as error:
            return SurfaceValidationReport(issues=(SurfaceValidationIssue(
                severity=ValidationSeverity.ERROR, code=error.code, message=error.message,
            ),))
        return SurfaceValidationReport()
    return validate_surface_semantics(
        fragment_surface_context(fragment, base_workflow),
        semantic_paths=semantic_paths, base_workflow=base_workflow, graph=graph,
    )


__all__ = [
    "SemanticRecordReference",
    "SurfaceValidationIssue",
    "SurfaceValidationReport",
    "ValidationSeverity",
    "extract_semantic_record_references",
    "resolve_expression_references",
    "resolve_record_type",
    "validate_surface_semantics",
    "validate_surface_fragment_semantics",
]
