"""Evaluate semantic predicates against normalized Portfolio data.

This is the second filtering realization: predicates not safely expressible as
provider input constraints are evaluated after normalization and prune candidate
Portfolios without changing the semantic condition itself.
"""

from __future__ import annotations

from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_METHOD

from collections.abc import Mapping
from functools import reduce
import math
import operator
import re
from typing import Any

from alertissimo.data_layer.representations import Portfolio, SemanticRecord
from alertissimo.data_layer.runtime.classification_headline import (
    HEADLINE_FIELDS, compare_taxa, headline_reference, classification_derived_reference, is_headline_record, materialize_headlines, materialize_native_classifications,
)
from alertissimo.orchestration.ir.predicates import (
    AggregateOperand, ElementReference, QuantifierPredicate, _collection_paths,
    BooleanPredicate,
    ComparisonPredicate,
    ExistsPredicate,
    Expression,
    predicate_children,
    NotPredicate,
    Predicate,
    PredicateLiteral,
    SemanticReference, SpatialRelation, TemporalRelation,
    iter_semantic_references,
)


_COMPARATORS = {
    "=": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
_ARITHMETIC = {
    "plus": operator.add,
    "minus": operator.sub,
    "times": operator.mul,
    "divide": operator.truediv,
}
_MISSING = object()


def _finite_number(value):
    return type(value) is int or type(value) is float and math.isfinite(value)


def _record_parts(semantic_type: str) -> tuple[str, str | None, str | None]:
    noun, at, qualifiers = semantic_type.partition("@")
    if not at:
        return noun, None, None
    producer, colon, channel = qualifiers.partition(":")
    return noun, producer or None, (channel or None) if colon else None


def _selector(reference: SemanticReference) -> tuple[str, str | None, str | None, str | None]:
    return reference.semantic_type, reference.producer, reference.channel, reference.set_name


def _record_matches(record: SemanticRecord, reference: SemanticReference, portfolio: Portfolio) -> bool:
    noun, producer, channel = _record_parts(record.semantic_type)
    if noun != reference.semantic_type:
        return False
    if reference.producer is not None and producer != reference.producer:
        return False
    if channel is None and reference.channel is not None and record.internal_source is not None:
        # Legacy fixed-producer records (for example classification@fink) omit
        # the channel suffix. Only their own execution provenance can supply it;
        # another broker present in the Portfolio is not evidence for this record.
        execution = portfolio.execution(record.internal_source.internal_execution_id)
        channel = execution.broker if execution is not None else None
    if reference.channel is not None and channel != reference.channel:
        return False
    return True


def _record_value(record: SemanticRecord, reference: SemanticReference, portfolio: Portfolio) -> Any:
    if not _record_matches(record, reference, portfolio):
        return _MISSING
    if not reference.field_path:
        return True
    if reference.field_path == "best.taxon" and reference.semantic_type == "classification" and (
        record.get("best.status") != "available" or record.get("best.scope") != "candidate"
    ):
        return _MISSING
    return record.get(reference.field_path, _MISSING)


def _available(value: Any) -> bool:
    return value is not _MISSING and value is not None and not (
        isinstance(value, float) and not math.isfinite(value)
    )


def _existing_component(record, reference, portfolio, *, value=_MISSING):
    if value is _MISSING:
        value = _record_value(record, reference, portfolio)
    if reference.field_path and not _collection_paths().is_scalar_path(reference.ontology_path):
        if value is _MISSING:
            value = _lookup(record, reference.field_path)
        if value is _MISSING:
            values = (v for key, v in record.fields.items() if key.startswith(reference.field_path + "."))
            if reference.semantic_type == "classification" and reference.producer is None and reference.field_path == "best":
                # Unqualified best-container existence keeps asking about native
                # supplied fields, not newly attached interpretation metadata.
                values = (v for key, v in record.fields.items() if key.startswith("best.") and key not in HEADLINE_FIELDS)
            return any(_available(v) and (bool(v) if isinstance(v, (Mapping, tuple, list)) else True) for v in values)
        return _available(value) and (bool(value) if isinstance(value, (Mapping, tuple, list)) else True)
    return _available(value)


def _unknown_feature(record, reference):
    from alertissimo.data_layer.semantic_model.semantic_paths import SUMMARY_FEATURE_CONTAINER
    return (reference.semantic_type == "summary"
            and SUMMARY_FEATURE_CONTAINER.fullmatch(reference.field_path.rpartition(".")[0])
            and record.get(reference.field_path, _MISSING) is None)


def _compare(left: Any, operator_name: str, right: Any) -> bool | None:
    """None is unavailable evidence, and must remain unavailable under NOT."""
    if not _available(left) or not _available(right):
        return None
    numeric = (int, float)
    if isinstance(left, bool) or isinstance(right, bool):
        compatible = isinstance(left, bool) and isinstance(right, bool)
    else:
        compatible = (
            isinstance(left, numeric) and isinstance(right, numeric)
            or isinstance(left, str) and isinstance(right, str)
        )
    if not compatible:
        return None
    try:
        return bool(_COMPARATORS[operator_name](left, right))
    except (TypeError, ValueError):
        return None


def _matching_records(
    portfolio: Portfolio,
    selector: tuple[str, str | None, str | None, str | None],
) -> tuple[SemanticRecord, ...]:
    probe = SemanticReference(
        semantic_type=selector[0],
        producer=selector[1],
        channel=selector[2],
    )
    return tuple(record for record in portfolio.records if _record_matches(record, probe, portfolio))


def _lookup(value: Any, path: str) -> Any:
    """Read normalized flat fields and nested collection-element dictionaries."""
    if isinstance(value, SemanticRecord):
        value = value.fields
    parts = path.split(".") if path else ()
    for index, component in enumerate(parts):
        if not isinstance(value, Mapping):
            return _MISSING
        remainder = ".".join(parts[index:])
        if remainder in value:
            return value[remainder]
        value = value.get(component, _MISSING)
    return value


def _branch_present(value: Any, path: str) -> bool:
    if isinstance(value, SemanticRecord):
        value = value.fields
    if not isinstance(value, Mapping):
        return False
    if any(key == path or key.startswith(path + ".") for key in value):
        return True
    first, dot, rest = path.partition(".")
    return bool(dot and _branch_present(value.get(first, _MISSING), rest))


def _contest_pairs(record: SemanticRecord, prefix: str) -> tuple[tuple[str, str], ...]:
    """Read the delivered pairs on this assertion, preserving producer spelling."""
    measures = {"probability", "score"}
    pairs = {}
    for path in record.fields:
        if path.startswith(prefix + "."):
            parts = path[len(prefix) + 1:].split(".")
            if len(parts) == 3 and parts[0] and parts[1] and parts[2] in measures:
                pairs[parts[0], parts[1]] = None
    nested = _lookup(record, prefix)
    if isinstance(nested, Mapping):
        for positive, references in nested.items():
            if not isinstance(positive, str) or not positive or not isinstance(references, Mapping):
                continue
            for reference, fields in references.items():
                if isinstance(reference, str) and reference and isinstance(fields, Mapping) and measures.intersection(fields):
                    pairs[positive, reference] = None
    return tuple(pairs)


def _array_members(value: Any, path: str) -> tuple[tuple[Any, ...] | None, bool]:
    """Resolve an explicit array path within one product, retaining malformed gaps."""
    if isinstance(value, SemanticRecord):
        value = value.fields
    if not path:
        return (tuple(value), True) if isinstance(value, (tuple, list)) else (None, False)
    if isinstance(value, (tuple, list)):
        members, valid, found = [], True, not value
        for item in value:
            current, shape = _array_members(item, path)
            valid = valid and shape
            if current is not None:
                found = True
                members.extend(current)
        return (tuple(members) if found else None), valid
    if not isinstance(value, Mapping):
        return None, False
    if path in value:
        return _array_members(value[path], "")
    first, dot, rest = path.partition(".")
    if first not in value:
        return None, False
    return _array_members(value[first], rest if dot else "")


def _compare_interval(
    interval: tuple[int | float, int | float] | None,
    operator_name: str, value: int | float, *, integer: bool = False,
) -> bool | None:
    if interval is None:
        return None
    lower, upper = interval
    if operator_name in {"=", "!="}:
        equal = (False if value < lower or value > upper
                 or integer and type(value) is float and not value.is_integer()
                 else True if lower == upper == value else None)
        return equal if operator_name == "=" or equal is None else not equal
    if operator_name == "<":
        return True if upper < value else False if lower >= value else None
    if operator_name == "<=":
        return True if upper <= value else False if lower > value else None
    if operator_name == ">":
        return True if lower > value else False if upper <= value else None
    if operator_name == ">=":
        return True if lower >= value else False if upper < value else None
    raise ValueError(f"unknown comparison operator {operator_name!r}")


def _scalar_references(node):
    # Aggregates bind whole products/record collections independently of scalar
    # witness search; their references must never become a first-match choice.
    if isinstance(node, SemanticReference):
        yield node
    elif isinstance(node, ExistsPredicate) and isinstance(node.reference, SemanticReference):
        yield node.reference
    elif not isinstance(node, AggregateOperand):
        for child in predicate_children(node):
            yield from _scalar_references(child)


def _element_paths(node, filter_domain=None):
    """Collect this element's branch dependencies, respecting inner quantifiers.

    Expand an inner filter domain for membership before evaluating its condition;
    otherwise NOT inside an inner quantifier could admit another band's point.
    Nested aggregates bind their own elements and deliberately contribute no path.
    """
    if isinstance(node, ElementReference):
        yield node.field_path
    elif isinstance(node, ExistsPredicate) and isinstance(node.reference, ElementReference):
        yield node.reference.field_path
    elif isinstance(node, QuantifierPredicate) and node.parameter in {"band", "filter"}:
        for path in _element_paths(node.operand, filter_domain):
            domain = node.values or filter_domain
            if domain:
                for value in domain:
                    yield path.replace("{band}", value).replace("{filter}", value)
            else:
                yield path  # Unresolved domain must remain unavailable.
    elif not isinstance(node, AggregateOperand):
        for child in predicate_children(node):
            yield from _element_paths(child, filter_domain)


def evaluate_portfolio_predicate_truth(
    portfolio: Portfolio, predicate: Predicate, *, diagnostics: list[str] | None = None,
    collection_evidence: Mapping[tuple[str, ...], tuple[bool, frozenset[str]]] | None = None,
    graph=None,
    record_execution_ids: Mapping[str, frozenset[str]] | None = None,
    scoped_portfolios=None, unqualified_portfolio=None, evaluate_relation=None,
) -> bool | None:
    """Evaluate one predicate in the existing scalar witness search using Kleene logic.

    ``collection_evidence`` is transient explicit evidence keyed by record ID and
    exact array path, with (complete, delivered bands) values. A successful required
    component may also supply (Portfolio ID, qualified array) for an empty receipt.
    A third key member, "detections", restricts the proof to detections. A fourth
    key member names a branch whose mappings restrict its members to detections.
    Record collections always retain open completeness.
    ``record_execution_ids`` retains transient receipt ownership for collections
    assembled from multiple payloads of one execution. It narrows declaration
    lookup without inspecting array contents or inventing a single payload source.
    Diagnostics use the caller's existing warnings collector, including when a
    candidate is rejected. No Portfolio or runtime schema field is introduced.
    """
    selectors = tuple(dict.fromkeys(_selector(ref) for ref in _scalar_references(predicate)))
    references = tuple(iter_semantic_references(predicate))
    all_selectors = tuple(dict.fromkeys(_selector(ref) for ref in references))
    scopes = scoped_portfolios or {}
    default = unqualified_portfolio or portfolio
    records = {key: _matching_records(scopes.get(key[3], default), key) for key in all_selectors}
    for key in all_selectors:
        derived = key[1] == "headline" or any(headline_reference(ref) for ref in references if _selector(ref) == key)
        records[key] = tuple(r for r in records[key] if is_headline_record(r) == derived)
    bound: dict[tuple[str, str | None, str | None, str | None], SemanticRecord | None] = {}
    parameters: dict[str, str] = {}
    aggregate_cache: dict[tuple, tuple[int | float, int | float] | None] = {}
    branch_cache = {}
    mapping_cache = {}
    evidence = dict(collection_evidence or {})
    by_id = {record.internal_record_id: record for record in portfolio.records}
    parents = {}
    for edge in portfolio.edges:
        derived, source = by_id.get(edge.subject), by_id.get(edge.target)
        if (edge.edge_type == "--derived_from-->" and derived is not None and source is not None
            and derived.semantic_type in {"lightcurve@photometry_v1:alertissimo", "lightcurve@composite:alertissimo"}):
            parents.setdefault(derived.internal_record_id, []).append(source)
    for identifier, sources in parents.items():
        derived = by_id[identifier]
        for name in ("points", "forced_photometry_points", "magnitude_rate_points", "color_points"):
            if name not in derived.fields:
                continue
            parent = name if name in {"points", "forced_photometry_points"} else "points"
            # Rubin composite points may include forced epochs outside a broker's detection population.
            if parent == "points" and any(s.semantic_type.startswith("lightcurve@lsst:") and
                                         s.get("forced_photometry_points") for s in sources):
                continue
            for suffix in ((), ("detections",)) if name == parent else ((),):
                proofs = [evidence.get((source.internal_record_id.value, parent, *suffix)) for source in sources]
                if not proofs or not all(proof and proof[0] for proof in proofs):
                    continue
                if name != parent:
                    from alertissimo.orchestration.derivation.derive import _photometry_complete_array
                    if not all(_photometry_complete_array(source, name) for source in sources):
                        continue
                evidence[(identifier.value, name, *suffix)] = (True, frozenset().union(*(p[1] for p in proofs)))

    def product_key(record):
        noun, producer, channel = _record_parts(record.semantic_type)
        if channel is None and record.internal_source is not None:
            execution = portfolio.execution(record.internal_source.internal_execution_id)
            channel = execution.broker if execution is not None else None
        return noun + ("@" + producer if producer else "") + (":" + channel if producer and channel else "")

    def collection_proof(owner, path, groups, detection_only):
        proof = evidence.get((owner, path), (False, frozenset()))
        scoped = evidence.get((owner, path, "detections"))
        if scoped is not None and scoped[0] is True and (detection_only or any(
            all((owner, path, "detections", branch) in evidence for branch in alternatives)
            for alternatives in groups
        )):
            return scoped
        return proof

    def empty_products(reference, groups, detection_only):
        path = substitute(reference.field_path)
        result = set()
        for key, proof in evidence.items():
            if len(key) > 3:
                continue
            owner, qualified = key[:2]
            if owner != portfolio.internal_portfolio_id.value or proof[0] is not True:
                continue
            head, _, field = qualified.partition(".")
            noun, _, qualifiers = head.partition("@")
            producer, _, channel = qualifiers.partition(":")
            if (noun == reference.semantic_type and field == path
                and reference.producer in (None, producer) and reference.channel in (None, channel)
                and collection_proof(owner, qualified, groups, detection_only)[0]):
                result.add(head)
        return result

    def substitute(path):
        path = path.replace("{filter}", "{band}")
        if any(name not in parameters for name in re.findall(r"\{([^{}]+)\}", path)):
            return None
        return re.sub(r"\{([^{}]+)\}", lambda match: parameters[match.group(1)], path)

    def matching(reference):
        return records.get(_selector(reference), ())

    def declared_filters(node, collection=None):
        from .models import summary_object_identity
        from alertissimo.orchestration.ir.predicates import declared_band_domains
        identity = summary_object_identity(portfolio)
        if identity is None and not any(ref.semantic_type == "crossmatch" for ref in
                                        iter_semantic_references(node, collection)):
            return None
        domains = declared_band_domains(node, semantic_paths=_collection_paths(), origins=(identity[0],) if identity else (),
                                          collection=collection)
        return domains[0] if domains and all(domain == domains[0] for domain in domains) else None

    def ambiguous(reference, matches):
        from .models import summary_object_identity
        identity = summary_object_identity(portfolio)
        candidate = (f"{identity[0]}/{identity[1]}" if identity is not None
                     else portfolio.internal_portfolio_id.value)
        label = reference.qualified_record_type + ("." + reference.field_path if reference.field_path else "")
        message = f"ambiguous_product: candidate={candidate} selector={label} matches={len(matches)}"
        if diagnostics is not None and message not in diagnostics:
            diagnostics.append(message)

    def branch_requirements(collection, paths, *, leaf_membership=True):
        paths = tuple(paths)
        cache_key = (collection, paths, leaf_membership, tuple(sorted(parameters.items())))
        if cache_key in branch_cache:
            return branch_cache[cache_key]
        absolute = collection.ontology_path
        groups, bands = {}, set()
        model = _collection_paths()
        for path in paths:
            full = absolute + ("." + path if path else "")
            relative_path = substitute(path)
            use_parent = leaf_membership and collection.field_path and relative_path is not None
            parent = relative_path.rpartition(".")[0] if use_parent else None
            scoped = False
            for prefix, parameter in model.parameter_scopes(full):
                resolved = substitute(prefix)
                if resolved is None:
                    continue
                if parameter == "band":
                    bands.add(resolved.rsplit(".", 1)[-1])
                if prefix.startswith(absolute + "."):
                    scoped = True
                    relative = resolved[len(absolute) + 1:]
                    groups.setdefault(parameter, set()).add(parent or relative)
            if use_parent and not scoped:
                groups.setdefault(None, set()).add(parent)
        if len(groups) > 1:
            # Ancillary conditions on a band-scoped member still see missing values.
            groups.pop(None, None)
        result = tuple(tuple(paths) for paths in groups.values()), frozenset(bands)
        branch_cache[cache_key] = result
        return result

    def member(item, groups):
        return all(any(not path or _branch_present(item, path) for path in alternatives) for alternatives in groups)

    def absent_parameter_branch(operand, element, collection):
        if isinstance(operand, Expression):
            return any(absent_parameter_branch(child, element, collection) for child in operand.operands)
        if not isinstance(operand, ElementReference) or collection is None:
            return False
        groups, _ = branch_requirements(collection, (operand.field_path,), leaf_membership=False)
        return not member(element, groups)

    def detection_condition(node, negate=False):
        """A sufficient Boolean proof that every selected member is a detection."""
        if isinstance(node, NotPredicate):
            return detection_condition(node.operand, not negate)
        if isinstance(node, BooleanPredicate):
            values = tuple(detection_condition(child, negate) for child in node.operands)
            conjunction = (node.operator == "and") != negate
            return any(values) if conjunction else all(values)
        if not isinstance(node, ComparisonPredicate) or node.operator not in {"=", "!="}:
            return False
        left, right = node.left, node.right
        if isinstance(right, ElementReference):
            left, right = right, left
        if not isinstance(left, ElementReference) or not isinstance(right, PredicateLiteral) or type(right.value) is not bool:
            return False
        path = left.field_path.split(".")
        if len(path) != 3 or path[0] != "photometry" or path[-1] != "upper_limit":
            return False
        equals = (node.operator == "=") != negate
        return (equals and right.value is False) or (not equals and right.value is True)

    def mapped_fields(record):
        from alertissimo.data_layer.runtime.capability_graph import build_capability_graph, semantic_record_noun_matches
        from .models import summary_object_identity

        noun, producer, channel = _record_parts(product_key(record))
        capabilities = graph or build_capability_graph()
        identity = summary_object_identity(portfolio)
        origin = identity[0] if identity else None
        executions = {item.internal_execution_id.value: item for item in portfolio.executions}
        if record.internal_source is not None:
            owner_ids = (record.internal_source.internal_execution_id.value,)
        else:
            owner_ids = (record_execution_ids or {}).get(record.internal_record_id.value, ())
            if not owner_ids and len(executions) == 1:
                owner_ids = tuple(executions)
        owners = tuple(executions[identifier] for identifier in owner_ids if identifier in executions)
        routes = {(item.broker, item.origin, item.endpoint) for item in owners}
        payload = record.internal_source.payload_key if record.internal_source else None
        key = (noun, producer, channel, origin, frozenset(routes), payload)
        if key in mapping_cache:
            return mapping_cache[key]
        fields = tuple(
            field for field in capabilities.field_mapping_capabilities
            if ((field.broker, field.origin, field.endpoint) in routes if routes else
                (origin is None or field.origin == origin) and (channel is None or field.broker == channel))
            and (payload is None or field.payload_key == payload)
            and semantic_record_noun_matches(field.semantic_record_type, noun)
            and ((mapped_producer := _record_parts(field.semantic_record_type)[1]) == producer
                 or (mapped_producer or "").startswith("{") or producer == "headline")
        )
        mapping_cache[key] = fields
        return fields

    def mapped_condition(record, collection, paths):
        from alertissimo.orchestration.validation import predicate_material_gaps

        if not paths:
            return True
        fields = mapped_fields(record)
        # A disjunction can establish membership through any mapped operand.
        # Other operands on the same member still evaluate via Kleene logic.
        return any(not predicate_material_gaps(
            ExistsPredicate(reference=collection.model_copy(update={"field_path": ".".join(
                part for part in (collection.field_path, substitute(path) or path) if part
            )})), fields, broker="", allow_parameters=True
        ) for path in paths)

    def array_candidate(record, path):
        """Use mappings of this product/payload, even when its array is missing."""
        from alertissimo.data_layer.runtime.capability_graph import declared_collection_products
        from alertissimo.orchestration.ir.models import LIGHTCURVE_DERIVATION_ARRAYS

        noun, producer, channel = _record_parts(record.semantic_type)
        root = path.split(".", 1)[0]
        if channel == "alertissimo" and noun in {"lightcurve", "color_magnitude", "color_color"}:
            return root in record.fields and (
                root in LIGHTCURVE_DERIVATION_ARRAYS if noun == "lightcurve" else root == "points"
            )
        return any(noun == n and producer == p and channel in (None, c) and root in arrays
                   for n, p, c, _, arrays in declared_collection_products(mapped_fields(record)))

    def combined_array_members(collection, matches, empties, groups, detection_only):
        path = substitute(collection.field_path)
        if path is None:
            return None, False, frozenset()
        items = []
        complete = bool(matches or empties)
        delivered = []
        nonempty_products = set()
        for record in matches:
            members, valid = _array_members(record, path)
            proof = collection_proof(record.internal_record_id.value, path, groups, detection_only)
            if members or not valid and _lookup(record, path) is not _MISSING:
                nonempty_products.add(product_key(record))
            if not members and product_key(record) in empties and (
                valid or _lookup(record, path) is _MISSING
            ):
                continue
            complete = complete and valid and members is not None and proof[0] is True
            delivered.append(frozenset(proof[1]))
            items.extend(members or ())
        for product in empties - nonempty_products:
            proof = collection_proof(portfolio.internal_portfolio_id.value, product + "." + path,
                                     groups, detection_only)
            delivered.append(frozenset(proof[1]))
        bands = frozenset.intersection(*delivered) if delivered else frozenset()
        return tuple(items), complete, bands

    def aggregate(node):
        cache_key = (node, tuple(sorted(parameters.items())))
        if cache_key in aggregate_cache:
            return aggregate_cache[cache_key]
        reference = node.reference
        pool = node.combine and (reference.producer is None or reference.channel is None)
        projection = None
        collection = reference
        if node.function != "count":
            boundary = _collection_paths().array_boundaries(reference.ontology_path)[-1]
            field = boundary.partition(".")[2]
            collection = reference.model_copy(update={"field_path": field})
            projection = reference.field_path[len(field) + 1:]
        detection_only = node.function == "count" and detection_condition(node.condition)
        relative_paths = (projection,) if projection is not None else tuple(_element_paths(
            node.condition, declared_filters(node.condition, collection) if node.condition is not None else None))
        groups, bands = branch_requirements(collection, relative_paths, leaf_membership=node.function == "count")
        matches = matching(reference)
        if collection.field_path:
            matches = tuple(record for record in matches if array_candidate(record, collection.field_path))
        if node.combine and relative_paths:
            matches = tuple(record for record in matches if (
                record.semantic_type.endswith(":alertissimo")
                and record.semantic_type.partition("@")[0] in {"lightcurve", "color_magnitude", "color_color"}
                or mapped_condition(record, collection, relative_paths)
            ))
        empties = empty_products(collection, groups, detection_only) if collection.field_path else set()
        if not pool and empties and (len({product_key(r) for r in matches} | empties) > 1 or len(matches) > 1):
            ambiguous(collection, tuple(matches) + tuple(empties))
            aggregate_cache[cache_key] = None
            return None
        complete, delivered = False, frozenset()
        malformed_array = False
        if not collection.field_path:
            # Record counts never pool lightcurve point representations.
            items = matches if matches else None
        elif pool:
            items, complete, delivered = combined_array_members(collection, matches, empties, groups, detection_only)
        elif len(matches) > 1:
            ambiguous(collection, matches)
            aggregate_cache[cache_key] = None
            return None
        elif not matches:
            items = None
        else:
            record = matches[0]
            path = substitute(collection.field_path)
            if path is None:
                items = None
            else:
                items, shape_valid = _array_members(record, path)
                malformed_array = not shape_valid and _lookup(record, path) is not _MISSING
                proof = collection_proof(record.internal_record_id.value, path, groups, detection_only)
                complete = proof[0] is True and shape_valid and items is not None
                delivered = frozenset(proof[1])
        if not pool and empties and not malformed_array and (items is None or not items):
            items, complete, delivered = (), True, frozenset()
            for product in empties:
                receipt = collection_proof(portfolio.internal_portfolio_id.value,
                                           product + "." + substitute(collection.field_path),
                                           groups, detection_only)
                delivered |= frozenset(receipt[1])
        complete = complete and bands <= delivered
        if items is None:
            result = (0, math.inf) if node.function == "count" else (-math.inf, math.inf)
        else:
            items = tuple(item for item in items if member(item, groups))
            if node.member_scope is not None:
                items = tuple(item for item in items if evaluate(node.member_scope, element=item,
                              collection=collection, combining=node.combine) is True)
            if node.require_members and complete and not items:
                result = None
            elif node.function == "count":
                lower = unknown = 0
                for item in items:
                    evaluated = item
                    if not complete and "from_upper_limit" in relative_paths:
                        evaluated = {**item, "from_upper_limit": None}
                    value = True if node.condition is None else evaluate(node.condition, element=evaluated, collection=collection, combining=node.combine)
                    lower += value is True
                    unknown += value is None
                result = (lower, lower + unknown if complete else math.inf)
            else:
                known, unknown = [], False
                path = substitute(projection)
                for item in items:
                    value = _lookup(item, path) if path is not None else _MISSING
                    if type(value) is int or type(value) is float and math.isfinite(value):
                        known.append(value)
                    else:
                        unknown = True
                if not known:
                    result = None if complete and not items else (-math.inf, math.inf)
                elif node.function == "min":
                    smallest = min(known)
                    result = (smallest if complete and not unknown else -math.inf, smallest)
                else:
                    largest = max(known)
                    result = (largest, largest if complete and not unknown else math.inf)
        aggregate_cache[cache_key] = result
        return result

    def arithmetic_epoch(operand, value):
        from alertissimo.data_layer.transforms.temporal import mjd_to_utc

        record = bound.get(_selector(operand))
        origin = _record_parts(record.semantic_type)[1]
        if origin not in {"ztf", "lsst"} and record.internal_source is not None:
            execution = portfolio.execution(record.internal_source.internal_execution_id)
            if execution is not None:
                origin = execution.origin
        return mjd_to_utc(value, "tai" if origin == "lsst" else "utc")

    def operand_value(operand, element, *, taxon_collection=None):
        if isinstance(operand, PredicateLiteral):
            return operand.value
        if isinstance(operand, Expression):
            values = tuple(operand_value(child, element, taxon_collection=taxon_collection)
                           for child in operand.operands)
            if not all(_finite_number(value) for value in values):
                return _MISSING
            try:
                if operand.epoch_difference and isinstance(operand.operands[0], SemanticReference):
                    # Element-relative epochs share a time scale within one row.
                    values = tuple(arithmetic_epoch(child, value)
                                   for child, value in zip(operand.operands, values))
                result = reduce(_ARITHMETIC[operand.operator], values)
            except (ArithmeticError, ValueError):
                return _MISSING
            return result if _finite_number(result) else _MISSING
        if isinstance(operand, ElementReference):
            path = substitute(operand.field_path)
            if (path == "best.taxon" and isinstance(element, SemanticRecord)
                    and taxon_collection is not None and taxon_collection.ontology_path == "classification"):
                return _record_value(element, taxon_collection.model_copy(update={"field_path": path}), portfolio)
            return _lookup(element, path) if element is not None and path is not None else _MISSING
        if not isinstance(operand, SemanticReference):
            return _MISSING
        record = bound.get(_selector(operand))
        if record is None:
            return _MISSING
        path = substitute(operand.field_path)
        if path is None:
            return _MISSING
        reference = operand.model_copy(update={"field_path": path}) if path != operand.field_path else operand
        value = _record_value(record, reference, portfolio)
        if value is _MISSING and path != operand.field_path:
            value = _lookup(record, path)
        return value

    def domain_assertion(node, reference, element, collection):
        key = _selector(reference)
        if isinstance(element, SemanticRecord) and collection is not None and _selector(collection) == key:
            return element
        if node.quantifier == "any" and (isinstance(node.parameter, tuple)
                                        or reference.producer is None and reference.channel is None):
            return bound.get(key)
        matches = matching(reference)
        if len(matches) > 1:
            ambiguous(reference, matches)
            return None
        return matches[0] if matches else None

    def output_domain(node, element, collection):
        refs = iter_semantic_references(node.operand, collection)
        reference = next((ref for ref in refs if "{output}" in ref.field_path), None)
        if reference is None:
            return None, None, None
        record = domain_assertion(node, reference, element, collection)
        if record is None:
            return None, None, None
        prefix = reference.field_path.partition("{output}")[0].rstrip(".")
        prefix = substitute(prefix)
        if prefix is None:
            return None, None, None
        names = []
        nested = _lookup(record, prefix)
        if isinstance(nested, Mapping):
            names.extend(str(name) for name in nested)
        for path in record.fields:
            if path.startswith(prefix + "."):
                names.append(path[len(prefix) + 1:].split(".", 1)[0])
        domain = tuple(dict.fromkeys(name for name in names if name))
        if node.values is not None:
            if not set(node.values) <= set(domain):
                return None, None, None
            domain = node.values
        return domain, _selector(reference), record

    def quantify(node, negate, element, collection, combining):
        contest = isinstance(node.parameter, tuple)
        names = node.parameter if contest else ("band" if node.parameter == "filter" else node.parameter,)
        key = record = None
        if node.parameter in {"band", "filter"}:
            domain = declared_filters(node.operand, collection)
            if node.values is not None:
                domain = node.values if domain is not None and set(node.values) <= set(domain) else None
        elif contest:
            reference = next((ref for ref in iter_semantic_references(node.operand, collection)
                              if ".{positive}.{reference}" in ref.field_path), None)
            if reference is None:
                return None
            key = _selector(reference)
            record = domain_assertion(node, reference, element, collection)
            prefix = reference.field_path.split(".{positive}", 1)[0]
            domain = _contest_pairs(record, prefix) if record is not None else ()
        else:
            domain, key, record = output_domain(node, element, collection)
        if not domain:
            return None  # Empty or unavailable domains remain unknown under NOT too.
        previous_parameters = {name: parameters.get(name, _MISSING) for name in names}
        previous_record = bound.get(key, _MISSING) if key is not None else _MISSING
        conjunction = (node.quantifier == "every") != negate
        unknown = False
        try:
            if key is not None:
                bound[key] = record
            for value in domain:
                parameters.update(zip(names, value if contest else (value,), strict=True))
                result = evaluate(node.operand, negate=negate, element=element, collection=collection, combining=combining)
                if result is None:
                    unknown = True
                elif result != conjunction:
                    return result
            return None if unknown else conjunction
        finally:
            for name, previous in previous_parameters.items():
                if previous is _MISSING:
                    parameters.pop(name, None)
                else:
                    parameters[name] = previous
            if key is not None:
                if previous_record is _MISSING:
                    bound.pop(key, None)
                else:
                    bound[key] = previous_record

    def evaluate(node, *, negate=False, element=None, collection=None, combining=False):
        if isinstance(node, NotPredicate):
            return evaluate(node.operand, negate=not negate, element=element, collection=collection, combining=combining)
        if isinstance(node, QuantifierPredicate):
            return quantify(node, negate, element, collection, combining)
        if isinstance(node, ExistsPredicate) and negate and isinstance(node.reference, SemanticReference):
            # Preserve explicit scalar NOT EXISTS across the whole current view.
            path = substitute(node.reference.field_path)
            if path is None:
                return None
            reference = node.reference.model_copy(update={"field_path": path})
            if any("{" + name + "}" in node.reference.field_path for name in ("output", "positive", "reference")):
                # Data-derived quantifiers check existence on the bound assertion.
                record = bound.get(_selector(node.reference))
                return not (record is not None and _existing_component(
                    record, reference, portfolio, value=operand_value(node.reference, element)))
            candidates = records[_selector(node.reference)]
            if any(_existing_component(record, reference, portfolio) for record in candidates):
                return False
            return None if any(_unknown_feature(record, reference) for record in candidates) else True
        if isinstance(node, ComparisonPredicate):
            left_aggregate = isinstance(node.left, AggregateOperand)
            right_aggregate = isinstance(node.right, AggregateOperand)
            if left_aggregate or right_aggregate:
                selected = node.left if left_aggregate else node.right
                literal = node.right if left_aggregate else node.left
                operation = node.operator if left_aggregate else {
                    "=": "=", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<=",
                }[node.operator]
                value = _compare_interval(aggregate(selected), operation, literal.value,
                                          integer=selected.function == "count")
            elif (absent_parameter_branch(node.left, element, collection)
                  or absent_parameter_branch(node.right, element, collection)):
                # A different band is outside this operand's scope. Missing
                # values within the selected band still use Kleene logic.
                value = False
            elif isinstance(node.right, PredicateLiteral) and isinstance(node.right.value, tuple):
                value = compare_taxa(operand_value(node.left, element, taxon_collection=collection), node.right.value, node.operator)
            elif isinstance(node.left, PredicateLiteral) and isinstance(node.left.value, tuple):
                value = compare_taxa(operand_value(node.right, element, taxon_collection=collection), node.left.value, node.operator)
            else:
                value = _compare(operand_value(node.left, element), node.operator, operand_value(node.right, element))
        elif isinstance(node, ExistsPredicate):
            if isinstance(node.reference, SemanticReference) and _selector(node.reference) not in bound:
                return None
            if isinstance(node.reference, SemanticReference):
                record = bound.get(_selector(node.reference))
                path = substitute(node.reference.field_path)
                reference = node.reference.model_copy(update={"field_path": path}) if path is not None else None
                if record is not None and reference is not None and _unknown_feature(record, reference):
                    return None
                value = (record is not None and reference is not None and _existing_component(
                    record, reference, portfolio, value=operand_value(node.reference, element)))
            else:
                field = operand_value(node.reference, element)
                if absent_parameter_branch(node.reference, element, collection):
                    value = False
                else:
                    value = None if combining and not _available(field) else _available(field)
        elif evaluate_relation is not None and isinstance(node, (TemporalRelation, SpatialRelation)):
            value = evaluate_relation(node)
        elif isinstance(node, BooleanPredicate):
            conjunction = (node.operator == "and") != negate
            unknown = False
            for child in node.operands:
                value = evaluate(child, negate=negate, element=element, collection=collection, combining=combining)
                if value is None:
                    unknown = True
                elif value != conjunction:
                    return value
            return None if unknown else conjunction
        else:
            return None
        return None if value is None else (not value if negate else value)

    def search(index):
        value = evaluate(predicate)
        if value is not None or index == len(selectors):
            return value
        key = selectors[index]
        unknown = False
        try:
            for record in records[key] or (None,):
                bound[key] = record
                value = search(index + 1)
                if value is True:
                    return True
                unknown = unknown or value is None
        finally:
            bound.pop(key, None)
        return None if unknown else False

    return search(0)


def evaluate_portfolio_predicate(
    portfolio: Portfolio, predicate: Predicate, *, diagnostics: list[str] | None = None,
    collection_evidence: Mapping[tuple[str, ...], tuple[bool, frozenset[str]]] | None = None,
    graph=None,
    record_execution_ids: Mapping[str, frozenset[str]] | None = None,
) -> bool:
    """Select only established True; retain the existing Boolean caller contract."""
    return evaluate_portfolio_predicate_truth(
        portfolio, predicate, diagnostics=diagnostics, collection_evidence=collection_evidence, graph=graph,
        record_execution_ids=record_execution_ids,
    ) is True


def prune_portfolios(
    portfolios: tuple[Portfolio, ...] | list[Portfolio], predicate: Predicate,
    *, diagnostics: list[str] | None = None,
    collection_evidence=None, graph=None, record_execution_ids=None, summary_evidence=frozenset(),
) -> tuple[Portfolio, ...]:
    """Refine existing candidates without changing their scientific records."""
    from alertissimo.orchestration.ir.predicates import contains_collection_predicate
    if graph is None and contains_collection_predicate(predicate):
        from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
        graph = build_capability_graph()
    references = tuple(iter_semantic_references(predicate))
    if any(headline_reference(ref) for ref in references):
        portfolios = tuple(materialize_headlines(p) for p in portfolios)
    elif any(classification_derived_reference(ref) for ref in references):
        portfolios = tuple(materialize_native_classifications(p) for p in portfolios)

    def condition_view(portfolio):
        if not summary_evidence:
            return portfolio
        from dataclasses import replace
        groups = {}
        for record in portfolio.records:
            if record.semantic_type.startswith("summary@"):
                groups.setdefault(record.semantic_type, []).append(record)
        completed = {}
        for product, records in groups.items():
            targeted = [record for record in records if record.internal_source is not None
                        and record.internal_source.internal_execution_id.value in summary_evidence]
            if not targeted or len(records) == 1:
                continue
            fields, conflicts = {}, set()
            for record in records:
                for path, value in record.fields.items():
                    if not _available(value):
                        continue
                    if path in fields and fields[path] != value:
                        conflicts.add(path)
                    fields[path] = value
            completed[product] = replace(records[0], fields={
                path: value for path, value in fields.items() if path not in conflicts
            })
        if not completed:
            return portfolio
        return replace(portfolio, records=tuple(
            record for record in portfolio.records if record.semantic_type not in completed
        ) + tuple(completed.values()))

    return tuple(portfolio for portfolio in portfolios
                 if evaluate_portfolio_predicate(condition_view(portfolio), predicate, diagnostics=diagnostics,
                                                  collection_evidence=collection_evidence, graph=graph,
                                                  record_execution_ids=record_execution_ids))


__all__ = ["evaluate_portfolio_predicate", "evaluate_portfolio_predicate_truth", "prune_portfolios"]
