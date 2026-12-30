"""Broker headline derivation and immutable materialization over native evidence.

Provider policy and vocabulary live beside provider mappings. No network calls or
cross-method scoring; supplied best fields and earlier views remain unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path

import yaml

from . import safe_load_yaml

from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.representations import (
    InternalEdgeId, InternalPortfolioId, InternalRecordId, Portfolio, SemanticRecord,
)
from alertissimo.data_layer.semantic_model.semantic_paths import output_taxon_path


class HeadlinePolicyError(ValueError):
    """A reviewed policy is malformed; never treat this as missing evidence."""


SCOPES = frozenset({"candidate", "catalogue_association"})
STATUSES = frozenset({"candidate", "catalogue_association", "unreviewed"})
# Derived interpretation paths, distinct from native best.class/probability.
# Unqualified references to these paths still select the headline only.
HEADLINE_FIELDS = frozenset("best." + name for name in (
    "native_class", "taxon", "scope", "basis",
    "candidate_status", "subtype", "source_method", "source_version",
    "source_output", "native_probability", "native_score", "policy",
    "mapping_version", "policy_digest", "status", "error_code", "broker",
    "survey", "object_id", "input_record_ids", "considered_record_ids",
    "eligible_record_ids", "selected_record_ids", "observation_mjd", "evidence_digest",
))


NATIVE_CLASSIFICATION_FIELDS = HEADLINE_FIELDS - frozenset("best." + name for name in (
    "object_id", "input_record_ids", "considered_record_ids", "eligible_record_ids",
    "selected_record_ids", "observation_mjd", "evidence_digest",
))


def is_headline_record(record: SemanticRecord) -> bool:
    return record.semantic_type.startswith("classification@headline:")


def headline_reference(reference) -> bool:
    return (reference.semantic_type == "classification"
            and reference.producer in (None, "headline")
            and reference.field_path in HEADLINE_FIELDS)


def native_classification_reference(reference) -> bool:
    return (reference.semantic_type == "classification"
            and reference.producer not in (None, "headline")
            and reference.field_path in NATIVE_CLASSIFICATION_FIELDS)


def classification_derived_reference(reference) -> bool:
    return headline_reference(reference) or native_classification_reference(reference)


def classifier_label_is_exclusive(broker, origin, producer, label, other_producers):
    """Prove literal exclusivity from declared vocabularies, never returned data.

    Catalogue/unreviewed rows and sentinels can still supply raw best.class.
    Missing inventories or unknown/dynamic producers cannot establish exclusivity.
    """
    others = set(other_producers) - {producer}
    if not others:
        return True
    if not (PROVIDERS_ROOT / broker / origin / "classifiers.yaml").is_file():
        return False
    methods = {method["producer"]: method for method in load_policy(broker, origin)["classifiers"]}
    for name in others:
        method = methods.get(name)
        if method is None:
            return False
        labels = [row["label"] for row in method["vocabulary"] if "codes" in row] + method["sentinels"]
        if not labels or any(type(value) is type(label) and value == label for value in labels):
            return False
    return True


def classification_material_available(reference, outputs) -> bool:
    """Prove derived native fields from that producer's mapped input material."""
    if output_taxon_path(reference.ontology_path):
        return any(output_taxon_input(reference, field) for field in outputs)
    if headline_material_available(reference, outputs):
        return True
    if not native_classification_reference(reference):
        return False
    for field in outputs:
        noun, _, qualifiers = field.semantic_record_type.partition("@")
        producer, _, channel = qualifiers.partition(":")
        if (noun != "classification" or reference.channel not in (None, channel or field.broker)
            or producer != reference.producer and not (producer.startswith("{") and producer.endswith("}"))):
            continue
        path = PROVIDERS_ROOT / field.broker / field.origin / "classifiers.yaml"
        if path.is_file() and any(method["producer"] == reference.producer
                                 for method in load_policy(field.broker, field.origin)["classifiers"]):
            return True
    return False


def output_taxon_input(reference, field) -> bool:
    """Match a queried taxon to the native output that supplies its label or target."""
    noun, _, qualifiers = field.semantic_record_type.partition("@")
    producer, _, channel = qualifiers.partition(":")
    dynamic = producer.startswith("{") and producer.endswith("}")
    if (noun != reference.semantic_type or reference.channel not in (None, channel or field.broker)
        or reference.producer not in (None, producer) and not dynamic):
        return False
    declared, _, measure = field.relative_field_path.rpartition(".")
    requested = reference.field_path.removesuffix(".taxon")
    declared_parent, _, output = declared.rpartition(".")
    requested_parent, _, wanted = requested.rpartition(".")
    contest = requested_parent in {"contest", "classification.contest"}
    if contest:
        scope, _, positive = declared_parent.rpartition(".")
        if (scope != requested_parent or not positive or wanted not in (positive, "{positive}")
            or measure not in {"probability", "score"}):
            return False
    elif (declared_parent != requested_parent or not output
          or output != wanted and "{output}" not in (output, wanted)
          or measure not in {"class", "probability", "score"}):
        return False
    path = PROVIDERS_ROOT / field.broker / field.origin / "classifiers.yaml"
    if not path.is_file():
        return False
    methods = load_policy(field.broker, field.origin)["classifiers"]
    if requested == "transient.classification.best":
        return (field.broker == "lasair" and measure == "class"
                and any(method["producer"] == "sherlock" for method in methods))
    for method in methods:
        if method["producer"] not in (producer, reference.producer) and not (dynamic and reference.producer is None):
            continue
        if contest:
            # A delivered question can have an unreviewed positive. Material
            # proof admits it and the local comparison can stay unknown.
            label = declared.removeprefix(requested_parent + ".")
            if any("positive" in row and row["label"] == label for row in method["vocabulary"]):
                return True
            continue
        if measure == "class" and method["kind"] != "score_only":
            return True
        if measure != "class" and method["kind"] == "score_only" and any(
            row["label"] == output and row.get("codes") for row in method["vocabulary"]
        ):
            return True
    return False


def headline_search_predicate(predicate, *, broker, origin, graph):
    """Back-translate a headline or named-model taxon into native label searches.

    A headline taxon reaches a broker's search only where the provider's
    classifier policy declares its discovery route ``exact`` (decision D17):
    the search then selects on the classifier and label field the headline
    reads, and Alertissimo still verifies every candidate locally. Other routes
    return the declared reason, and the planner leaves that broker out of
    discovery with a note (D15). A named classifier keeps the rank-one
    label-contract rule. No resolved code tuple or unreviewed label becomes a
    provider parameter.
    """
    from alertissimo.orchestration.ir.predicates import (
        BooleanPredicate, ComparisonPredicate, PredicateLiteral, SemanticReference,
    )
    if not isinstance(predicate, ComparisonPredicate) or predicate.operator != "=":
        return None, "taxon discovery currently requires a positive taxon equality"
    reference, literal = predicate.left, predicate.right
    if isinstance(reference, PredicateLiteral):
        reference, literal = literal, reference
    if (not isinstance(reference, SemanticReference) or not classification_derived_reference(reference)
        or reference.field_path != "best.taxon" or reference.channel not in (None, broker)
        or not isinstance(literal, PredicateLiteral) or not isinstance(literal.value, tuple)):
        return None, "native classifier taxon discovery has no reviewed headline search audit"
    endpoints = graph.endpoints_for(broker, origin)
    if not endpoints or not (PROVIDERS_ROOT / broker / origin / "classifiers.yaml").is_file():
        return None, "taxon discovery requires a declared provider and reviewed classifier inventory"
    policy = load_policy(broker, origin)
    native = native_classification_reference(reference)
    selected = (reference.producer,) if native else policy["headline"]
    methods = [method for method in policy["classifiers"] if method["producer"] in selected]
    if not methods:
        return None, "taxon discovery has no reviewed named classifier" if native else "taxon discovery has no headline classifiers"
    route = policy.get("discovery") or {}
    if native:
        if any(method["kind"] != "model" or not method.get("allow_rank_one", True) for method in methods):
            return None, "native taxon discovery requires a non-conditional model with a rank-one label contract"
        if any(method.get("version_rule") != "label_contract" for method in methods):
            return None, "native taxon discovery has no reviewed rank-one label-contract search audit"
    elif route.get("status") != "exact":
        return None, route.get("reason") or "taxon discovery: this broker's search has no reviewed route for its headline class"
    # SQL bindings carry the headline field only where the route says its
    # unqualified class column is the headline classifier's own field.
    unqualified = not native and route.get("unqualified_class") is True
    def usable(item):
        return (item.operator == "=" and item.elasticsearch_field is None
                and (item.sql_column is None or unqualified))
    translated = None
    for endpoint in endpoints:
        bindings = graph.request_constraints_for(broker, origin, endpoint.endpoint)
        producers = [item for item in bindings if item.semantic_path == "classification.provenance.producer.name"
                     and usable(item)]
        leaves = []
        for method in methods:
            path = f"classification@{method['producer']}:{broker}.best.class"
            classes = [item for item in bindings if item.semantic_path == path and usable(item)]
            qualified = bool(classes)
            if not classes:
                classes = [item for item in bindings if item.semantic_path == "classification.best.class"
                           and usable(item)]
            if len(classes) != 1 or not qualified and not unqualified and len(producers) != 1:
                break
            for row in method["vocabulary"]:
                if not row.get("codes") or row["status"] != "candidate" or compare_taxa(tuple(row["codes"]), literal.value) is not True:
                    continue
                if ((classes[0].values is not None and not any(type(value) is type(row["label"]) and value == row["label"] for value in classes[0].values))
                    or not qualified and not unqualified and producers[0].values is not None
                    and method["producer"] not in producers[0].values):
                    owner = "classifier" if native else "headline"
                    return None, f"taxon discovery native bindings do not cover every reviewed {owner} label"
                leaves.append(ComparisonPredicate(
                    left=SemanticReference(semantic_type="classification", field_path="best.class",
                                           producer=None if unqualified and not qualified else method["producer"],
                                           channel=broker),
                    operator="=", right=PredicateLiteral(value=row["label"]),
                ))
        else:
            if not leaves:
                owner = "classifier" if native else "headline"
                return None, f"taxon discovery has no reviewed {owner} labels inside the requested code set"
            candidate = leaves[0] if len(leaves) == 1 else BooleanPredicate(operator="or", operands=tuple(leaves))
            if translated is not None and translated != candidate:
                return None, "taxon discovery has ambiguous native classifier search contracts"
            translated = candidate
    return (translated, None) if translated is not None else (
        None, "taxon discovery has no audited non-exact native class and classifier bindings",
    )


def _interpretation_digest(policy, producers, *, headline=False):
    """Hash only selected inventory entries and their used taxonomy ancestry.

    Aliases are resolved into IR codes before execution. Unrelated taxonomy nodes,
    non-selected classifiers and inventory-level narrative do not own this result.
    """
    methods = {method["producer"]: method for method in policy["classifiers"]}
    entries = [
        {key: value for key, value in methods[producer].items() if key != "citation_sources"}
        for producer in producers
    ]
    nodes = {node["code"]: node for node in load_taxonomy()["nodes"]}
    used = set()
    for method in entries:
        for row in method["vocabulary"]:
            codes = tuple(row.get("codes") or ()) + tuple(row.get("positive") or ()) + tuple(row.get("within") or ())
            for code in (nodes if 0 in codes else codes):
                while code is not None and code not in used:
                    used.add(code)
                    code = nodes[code]["parent"]
    content = {"classifiers": entries, "taxonomy": [nodes[code] for code in sorted(used)]}
    if headline:
        content["headline"] = list(producers)
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _translate_label(result, method, label):
    key = _key(label)
    if key in {_key(value) for value in method["sentinels"]}:
        return dict(result, **{"best.status": "sentinel"})
    row = next((value for value in method["vocabulary"] if "codes" in value and _key(value["label"]) == key), None)
    if row is None:
        return dict(result, **{"best.status": "error", "best.error_code": "unmapped_label"})
    result.update({"best.scope": row["scope"], "best.candidate_status": {
        "candidate": "candidate", "catalogue_association": "reported", "unreviewed": "unknown",
    }[row["status"]]})
    if row["status"] == "unreviewed":
        return dict(result, **{"best.status": "unreviewed"})
    if row.get("subtype") is not None:
        result["best.subtype"] = row["subtype"]
    if row["scope"] != "candidate" or row["codes"] is None:
        return dict(result, **{"best.status": "recognized_no_proposition"})
    result["best.taxon"] = _stored_taxon(row["codes"])
    result["best.status"] = "available"
    return result


def _stored_taxon(codes):
    return resolve_taxon_set(codes) if 0 in codes else tuple(sorted(codes))


def derive_output_taxa(fields, *, prefix, method, origin):
    """Recognize each delivered output independently of any selected classification."""
    if method is None or not method["vocabulary"]:
        return {}
    if (field := method.get("input_survey_field")) and fields.get(field) != origin:
        return {}
    if method.get("version_rule") == "exact" and _key(fields.get("provenance.producer.version")) not in {
        _key(version) for version in method["versions"]
    }:
        return {}
    statuses = {"candidate", "catalogue_association"} if prefix == "classification." else {"candidate"}
    reviewed = {_key(row["label"]): row["codes"] for row in method["vocabulary"]
                if row["status"] in statuses and row.get("codes")}
    if prefix == "transient.classification.":
        path = prefix + "best.taxon"
        codes = reviewed.get(_key(fields.get(prefix + "best.class")))
        return {path: _stored_taxon(codes)} if codes and path not in fields else {}
    positives = {row["label"]: row["positive"] for row in method["vocabulary"] if "positive" in row}
    targets = method["kind"] == "score_only"
    taxa = {}
    contest_taxa = {}
    for path, value in fields.items():
        if path.startswith(prefix + "contest."):
            label, _, measure = path.removeprefix(prefix + "contest.").rpartition(".")
            if (label in positives and measure in {"score", "probability"}
                and type(value) in (int, float) and math.isfinite(value)):
                positive = label.partition(".")[0]
                codes = positives[label]
                taxon_path = f"{prefix}contest.{positive}.taxon"
                contest_taxa.setdefault(taxon_path, set()).add(_stored_taxon(codes) if codes else None)
            continue
        if not path.startswith(prefix + "assessment."):
            continue
        output, _, measure = path.removeprefix(prefix + "assessment.").partition(".")
        if targets:
            if measure not in {"score", "probability"} or type(value) not in (int, float) or not math.isfinite(value):
                continue
            label = output
        elif measure == "class":
            label = value
        else:
            continue
        taxon_path = f"{prefix}assessment.{output}.taxon"
        if (codes := reviewed.get(_key(label))) and taxon_path not in fields:
            taxa[taxon_path] = _stored_taxon(codes)
    for path, codes in contest_taxa.items():
        if len(codes) == 1 and None not in codes and path not in fields:
            taxa[path], = codes
    return taxa


def derive_native_fields(record, *, broker, origin, policy=None):
    """Interpret this immutable assertion alone, never another version or method.

    Selected best.class wins. Otherwise explicit rank 1 is admitted unless the
    classifier disables it. Missing ranks never imply a probability maximum.
    Conditional input scope and exact version restrictions remain mandatory.
    """
    policy = load_policy(broker, origin) if policy is None else policy
    validate_policy(policy)
    if (policy["broker"], policy["origin"]) != (broker, origin):
        raise HeadlinePolicyError("wrong policy for requested broker/survey")
    producer = _producer(record)
    method = next((item for item in policy["classifiers"] if item["producer"] == producer), None)
    digest = _interpretation_digest(policy, (producer,) if method is not None else ())
    return _native_fields(record, broker=broker, origin=origin, policy=policy, method=method, digest=digest)


def _native_fields(record, *, broker, origin, policy, method, digest):
    """Translate one record with already validated, call-local inventory data."""
    producer = _producer(record)
    result = {"best.policy": policy["policy_id"], "best.mapping_version": policy["mapping_version"],
              "best.status": "missing", "best.policy_digest": digest,
              "best.source_method": producer,
              "best.source_version": record.get("provenance.producer.version"),
              "best.broker": broker, "best.survey": origin}
    if method is None:
        return dict(result, **{"best.status": "classifier_unreviewed"})
    basis = method.get("basis")
    if basis is None:
        basis = ("model" if method["kind"] == "conditional_model" else method["kind"]
                 if method["kind"] in {"model", "contextual", "broker_composite"} else None)
    if basis is not None:
        result["best.basis"] = basis
    if method["kind"] == "score_only":
        return dict(result, **{"best.status": "score_only"})
    outputs = _outputs(record, method.get("allow_rank_one", True))
    if not outputs:
        return result
    if field := method.get("input_survey_field"):
        if record.get(field) != origin:
            return dict(result, **{"best.status": "input_scope_unresolved"})
    if method.get("version_rule") == "exact" and _key(record.get("provenance.producer.version")) not in {
        _key(version) for version in method["versions"]
    }:
        return dict(result, **{"best.status": "unsupported_version"})
    if len({_key(label) for _, label in outputs}) != 1:
        return dict(result, **{"best.status": "conflict"})
    output, label = sorted(outputs, key=lambda item: item[0])[0]
    result.update({"best.native_class": label, "best.source_output": output})
    for metric in ("probability", "score"):
        values = {_key(record.get(path + "." + metric)) for path, _ in outputs}
        value = record.get(output + "." + metric)
        if len(values) == 1 and type(value) in (int, float) and math.isfinite(value):
            result["best.native_" + metric] = value
    return _translate_label(result, method, label)



def _native_record_id(raw_id, fields):
    digest = hashlib.sha256(json.dumps((raw_id.value, fields), sort_keys=True, default=str).encode()).hexdigest()
    return InternalRecordId(f"classification:{digest}")

def materialize_native_classifications(portfolio):
    """Attach one pinned interpretation to each native record in a new view.

    A changed record has a new immutable ID, with incident edges remapped. Raw
    fields/source receipts and prior Portfolios remain intact. Stored records do
    not reload policy during continuation or presentation.
    """
    protected_pairs = {(record.get("best.broker"), record.get("best.survey"))
                       for record in portfolio.records if is_headline_record(record)
                       and record.get("best.evidence_digest") == _headline_fingerprint(
                           portfolio, record.get("best.broker"), record.get("best.survey"))}
    stored = tuple(record for record in portfolio.records if record.has("best.policy_digest")
                   and not is_headline_record(record))
    records, replacements, policies, methods, digests = [], {}, {}, {}, {}
    for record in portfolio.records:
        if (_producer(record) in (None, "headline") or record.internal_source is None
            or record.has("best.policy_digest")):
            records.append(record)
            continue
        execution = portfolio.execution(record.internal_source.internal_execution_id)
        if execution is None or record.semantic_type.partition(":")[2] not in ("", execution.broker):
            records.append(record)
            continue
        pair = execution.broker, execution.origin
        if pair in protected_pairs:
            records.append(record)
            continue
        # Reused raw material can accompany its already stored interpretation.
        # Prove that exact immutable-ID derivation; do not merge by label/source.
        previous = next((item for item in stored if item.semantic_type == record.semantic_type
                         and item.internal_source == record.internal_source
                         and all(item.get(key) == value for key, value in record.fields.items())
                         and _native_record_id(record.internal_record_id, dict(item.fields)) == item.internal_record_id), None)
        if previous is not None:
            replacements[record.internal_record_id] = previous.internal_record_id
            records.append(previous)
            continue
        if pair not in policies:
            path = PROVIDERS_ROOT / pair[0] / pair[1] / "classifiers.yaml"
            policies[pair] = load_policy(*pair) if path.is_file() else None
            methods[pair] = ({item["producer"]: item for item in policies[pair]["classifiers"]}
                             if policies[pair] is not None else {})
        if policies[pair] is None:
            records.append(record)
            continue
        producer = _producer(record)
        method = methods[pair].get(producer)
        key = pair, producer
        if key not in digests:
            digests[key] = _interpretation_digest(policies[pair], (producer,) if method is not None else ())
        fields = _native_fields(record, broker=pair[0], origin=pair[1], policy=policies[pair],
                                method=method, digest=digests[key])
        fields = {**record.fields, **fields}
        identifier = _native_record_id(record.internal_record_id, fields)
        replacements[record.internal_record_id] = identifier
        records.append(replace(record, internal_record_id=identifier, fields=fields))
    if not replacements:
        return portfolio
    unique = {}
    for record in records:
        previous = unique.setdefault(record.internal_record_id, record)
        if previous != record:
            raise HeadlinePolicyError("conflicting stored classification interpretation")
    records = list(unique.values())
    digest = hashlib.sha256((portfolio.internal_portfolio_id.value + ":" + ":".join(
        record.internal_record_id.value for record in records)).encode()).hexdigest()
    identifier = InternalPortfolioId(f"portfolio:classification:{digest}")
    endpoints = {**replacements, portfolio.internal_portfolio_id: identifier}
    edges = []
    for edge in portfolio.edges:
        subject, target = endpoints.get(edge.subject, edge.subject), endpoints.get(edge.target, edge.target)
        if (subject, target) != (edge.subject, edge.target):
            digest = hashlib.sha256((edge.internal_edge_id.value + str(subject) + str(target)).encode()).hexdigest()
            edge = replace(edge, internal_edge_id=InternalEdgeId(f"edge:{digest}"), subject=subject, target=target)
        edges.append(edge)
    unique_edges = {}
    for edge in edges:
        previous = unique_edges.setdefault(edge.internal_edge_id, edge)
        if previous != edge:
            raise HeadlinePolicyError("conflicting remapped classification edge")
    return replace(portfolio, internal_portfolio_id=identifier, records=tuple(records), edges=tuple(unique_edges.values()))


def headline_material_available(reference, outputs) -> bool:
    """Prove derivability from mapped candidate classification, not field presence.

    An eligible route may return no label; its stored status then reports missing.
    Physical mappings remain physical: no synthetic mapping/pushdown is registered.
    """
    if not headline_reference(reference):
        return False
    pairs = {(field.broker, field.origin) for field in outputs
             if field.semantic_record_type.partition("@")[0] == "classification"
             and reference.channel in (None, field.broker)}
    return any((PROVIDERS_ROOT / broker / origin / "classifiers.yaml").is_file()
               for broker, origin in pairs)


def _headline_fingerprint(portfolio, broker, origin):
    native = tuple(record for record in portfolio.records if not is_headline_record(record))
    execution_ids = {item.internal_execution_id for item in portfolio.executions
                     if (item.broker, item.origin) == (broker, origin)}
    inputs = tuple(record for record in native if _producer(record) is not None
                   and record.internal_source is not None
                   and record.internal_source.internal_execution_id in execution_ids)
    linked = tuple(record for record in native if record.semantic_type.partition("@")[0] == "measurement"
                   and record.internal_source is not None
                   and any(record.internal_source == item.internal_source for item in inputs))
    identities = sorted({str(record.get("identity.object_id")) for record in native
                         if record.semantic_type.partition(":")[0] == f"summary@{origin}"
                         and record.get("identity.object_id") is not None})
    evidence = (identities, sorted((record.internal_record_id.value, record.semantic_type, dict(record.fields))
                                  for record in inputs + linked))
    return hashlib.sha256(json.dumps(evidence, sort_keys=True, default=str).encode()).hexdigest()


def materialize_headlines(portfolio: Portfolio, *, include_missing: bool = False) -> Portfolio:
    """Store one immutable interpretation per delivered broker/survey.

    Reuse a stored result when its native evidence is unchanged, even if current
    policy data changed. Deserialization/presentation never call this function.
    New material replaces derived records only in the new view; supplied native
    values and the old view remain intact. No synthetic execution is invented.
    """
    # A saved pre-C3 interpretation is immutable too. If its input evidence has
    # not changed, do not reinterpret it just to attach newly available metadata.
    stored_before = tuple(record for record in portfolio.records if is_headline_record(record))
    if stored_before:
        pairs = {(item.broker, item.origin) for item in portfolio.executions
                 if include_missing or any(record.internal_source is not None
                    and record.internal_source.internal_execution_id == item.internal_execution_id
                    and _producer(record) is not None and not is_headline_record(record)
                    for record in portfolio.records)}
        stored_pairs = {(record.get("best.broker"), record.get("best.survey")) for record in stored_before}
        if len(stored_pairs) == len(stored_before) and pairs <= stored_pairs and all(
            record.get("best.evidence_digest") == _headline_fingerprint(
                portfolio, record.get("best.broker"), record.get("best.survey"))
            for record in stored_before
        ):
            return portfolio
    portfolio = materialize_native_classifications(portfolio)
    native = tuple(r for r in portfolio.records if not is_headline_record(r))
    stored = tuple(r for r in portfolio.records if is_headline_record(r))
    headlines = []
    for broker, origin in sorted({(e.broker, e.origin) for e in portfolio.executions}):
        if not (PROVIDERS_ROOT / broker / origin / "classifiers.yaml").is_file():
            continue
        # Only identities belonging to this survey may acquire this headline.
        if not any(r.semantic_type.partition(":")[0] == f"summary@{origin}"
                   and r.get("identity.object_id") is not None for r in native):
            continue
        execution_ids = {e.internal_execution_id for e in portfolio.executions
                         if (e.broker, e.origin) == (broker, origin)}
        if not include_missing and not any(
            r.semantic_type.partition("@")[0] == "classification"
            and r.internal_source is not None and r.internal_source.internal_execution_id in execution_ids
            for r in native
        ) and not any(r.get("best.broker") == broker and r.get("best.survey") == origin for r in stored):
            continue
        fingerprint = _headline_fingerprint(portfolio, broker, origin)
        previous = [r for r in stored if r.get("best.broker") == broker
                    and r.get("best.survey") == origin
                    and r.get("best.evidence_digest") == fingerprint]
        if len(previous) == 1:
            headlines.append(previous[0])
            continue
        fields = derive_headline_fields(portfolio, broker=broker, origin=origin)
        fields["best.evidence_digest"] = fingerprint
        digest = hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()
        headlines.append(SemanticRecord(InternalRecordId(f"headline:{digest}"),
                                        f"classification@headline:{broker}", fields))
    records = native + tuple(headlines)
    if records == portfolio.records:
        return portfolio
    # New immutable content needs a new Portfolio ID; retain incident edges.
    digest = hashlib.sha256((portfolio.internal_portfolio_id.value + ":" + ":".join(
        r.internal_record_id.value for r in headlines)).encode()).hexdigest()
    identifier = InternalPortfolioId(f"portfolio:headline:{digest}")
    removed = {r.internal_record_id for r in stored} - {r.internal_record_id for r in headlines}
    edges = tuple(replace(edge,
                         subject=identifier if edge.subject == portfolio.internal_portfolio_id else edge.subject,
                         target=identifier if edge.target == portfolio.internal_portfolio_id else edge.target)
                  for edge in portfolio.edges if edge.subject not in removed and edge.target not in removed)
    return replace(portfolio, internal_portfolio_id=identifier, records=records, edges=edges)


def _key(value):
    # A numeric code and its string spelling are different upstream values.
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def validate_taxonomy(taxonomy: Mapping) -> None:
    """Reject ambiguous identifiers and malformed explicit ancestry on load."""
    if not isinstance(taxonomy, Mapping) or set(taxonomy) - {"external_taxonomies"} != {
        "schema_version", "taxonomy_id", "nodes", "aliases",
    } or type(taxonomy["schema_version"]) is not int or taxonomy["schema_version"] != 1:
        raise HeadlinePolicyError("invalid taxonomy schema")
    if not isinstance(taxonomy["taxonomy_id"], str) or not taxonomy["taxonomy_id"]:
        raise HeadlinePolicyError("taxonomy requires an identifier")
    if not isinstance(taxonomy["nodes"], list) or not taxonomy["nodes"]:
        raise HeadlinePolicyError("taxonomy requires nodes")
    external = taxonomy.get("external_taxonomies", {})
    if not isinstance(external, Mapping):
        raise HeadlinePolicyError("external_taxonomies must be a dictionary")
    for name, namespace in external.items():
        if not isinstance(name, str) or not name or not isinstance(namespace, Mapping) or set(namespace) != {"classes", "properties"}:
            raise HeadlinePolicyError("external taxonomy requires named classes and properties")
        for labels in namespace.values():
            if (not isinstance(labels, list) or not labels
                    or any(not isinstance(label, str) or not label for label in labels)
                    or len(labels) != len(set(labels))):
                raise HeadlinePolicyError("invalid external taxonomy labels")
    nodes = {}
    for node in taxonomy["nodes"]:
        if not isinstance(node, dict) or not {"code", "name", "parent", "origin"} <= node.keys() or set(node) - {
            "code", "name", "parent", "origin", "used_for",
        }:
            raise HeadlinePolicyError("invalid taxonomy node")
        code = node["code"]
        if type(code) is not int or code in nodes:
            raise HeadlinePolicyError("duplicate or invalid taxonomy code")
        if not isinstance(node["name"], str) or not node["name"]:
            raise HeadlinePolicyError("taxonomy node requires a name")
        if node["parent"] is not None and type(node["parent"]) is not int:
            raise HeadlinePolicyError("invalid taxonomy parent")
        if node["origin"] not in {"elasticc", "alertissimo"} or (
            node["origin"] == "alertissimo" and not (
                9000 <= code <= 9399 or code in {1200, 1300} and node["parent"] == 1000)
        ):
            raise HeadlinePolicyError("invalid taxonomy origin or extension range")
        if node["name"].endswith("/Other") and (
            not isinstance(node.get("used_for"), str) or not node["used_for"].strip()
        ):
            raise HeadlinePolicyError("/Other requires used_for")
        nodes[code] = node
    for code in nodes:
        seen = set()
        while code is not None:
            if code not in nodes:
                raise HeadlinePolicyError("taxonomy parent does not exist")
            if code in seen:
                raise HeadlinePolicyError("taxonomy ancestry contains a cycle")
            seen.add(code)
            code = nodes[code]["parent"]
    if not isinstance(taxonomy["aliases"], list):
        raise HeadlinePolicyError("taxonomy aliases must be a list")
    aliases = set()
    for row in taxonomy["aliases"]:
        if not isinstance(row, dict) or not {"alias", "codes"} <= row.keys() or set(row) - {"alias", "codes", "note"}:
            raise HeadlinePolicyError("invalid taxonomy alias")
        alias = row["alias"].strip().casefold() if isinstance(row["alias"], str) else ""
        if not alias or alias in aliases:
            raise HeadlinePolicyError("duplicate or invalid taxonomy alias")
        aliases.add(alias)
        codes = row["codes"]
        if not isinstance(codes, list) or not codes or any(type(c) is not int or c not in nodes for c in codes):
            raise HeadlinePolicyError("alias refers to invalid taxonomy codes")
        if len(set(codes)) != len(codes):
            raise HeadlinePolicyError("duplicate alias codes")


@lru_cache(maxsize=8)
def _cached_taxonomy(path: Path, digest: bytes, content: bytes) -> dict:
    """Validate the exact hashed snapshot; only defensive copies escape this cache."""
    taxonomy = safe_load_yaml(content, source=path)
    validate_taxonomy(taxonomy)
    return taxonomy


def load_taxonomy() -> dict:
    """Return a defensive copy of the validated content revision, never shared state."""
    path = (PROVIDERS_ROOT.parent / "semantic_model" / "classification_taxonomy.yaml").resolve()
    try:
        content = path.read_bytes()
        taxonomy = _cached_taxonomy(path, hashlib.sha256(content).digest(), content)
    except (OSError, yaml.YAMLError) as exc:
        raise HeadlinePolicyError(f"cannot read classification taxonomy: {exc}") from exc
    return deepcopy(taxonomy)


def resolve_taxon_set(codes, *, taxonomy=None) -> tuple[int, ...]:
    """Resolve a taxon set to its nodes and descendants; 0 includes every root.

    Meta's stored parent links are untouched. The union follows the current
    dictionary, including future roots, in every use (not only contests).
    """
    taxonomy = load_taxonomy() if taxonomy is None else taxonomy
    parents = {node["code"]: node["parent"] for node in taxonomy["nodes"]}
    if not isinstance(codes, (tuple, list)) or not codes or any(
        type(code) is not int or code not in parents for code in codes
    ):
        raise HeadlinePolicyError("taxon set requires dictionary integers")
    if 0 in codes:
        return tuple(sorted(parents))
    selected = set(codes)
    result = set()
    for code in parents:
        ancestor = code
        while ancestor is not None:
            if ancestor in selected:
                result.add(code)
                break
            ancestor = parents[ancestor]
    return tuple(sorted(result))


def resolve_taxon(value) -> tuple[int, ...]:
    """Resolve a surface literal once; the frozen IR never retains aliases."""
    from difflib import get_close_matches

    aliases = {row["alias"].strip().casefold(): tuple(sorted(row["codes"]))
               for row in load_taxonomy()["aliases"]}
    key = str(value).strip().casefold() if type(value) in (str, int) else ""
    if key not in aliases:
        suggestions = get_close_matches(key, aliases, n=5)
        raise ValueError(f"Unknown classification taxon {value!r}. Closest aliases: {', '.join(suggestions) or 'none'}")
    codes = aliases[key]
    return resolve_taxon_set(codes) if 0 in codes else codes


def compare_taxa(record_codes, query_codes: tuple[int, ...], operator: str = "=") -> bool | None:
    """Compare ordinary resolved taxon sets, including 0's all-root union."""
    taxonomy = load_taxonomy()
    parents = {node["code"]: node["parent"] for node in taxonomy["nodes"]}
    if not isinstance(record_codes, (tuple, list)) or not record_codes or any(
        type(code) is not int or code not in parents for code in record_codes
    ):
        return None
    if not isinstance(query_codes, tuple) or not query_codes or any(
        type(code) is not int or code not in parents for code in query_codes
    ):
        raise HeadlinePolicyError("taxon comparison requires resolved dictionary codes")
    if operator not in {"=", "!="}:
        raise HeadlinePolicyError("taxon comparison only supports = and !=")

    record = set(resolve_taxon_set(record_codes, taxonomy=taxonomy))
    query = set(resolve_taxon_set(query_codes, taxonomy=taxonomy))
    if record <= query:
        result = True
    elif record.isdisjoint(query):
        result = False
    else:
        return None
    return result if operator == "=" else not result


def format_taxa(codes) -> str | None:
    """Format stored codes without deriving or selecting any scientific result."""
    if not codes:
        return None
    nodes = {node["code"]: node for node in load_taxonomy()["nodes"]}
    return "; ".join(
        f"{code} {nodes[code]['name']}" + (" (Alertissimo ext.)" if nodes[code]["origin"] == "alertissimo" else "")
        if code in nodes else str(code) for code in codes
    )


def _validate_discovery(route) -> None:
    """A route declares whether its native class search tests the headline class.

    ``exact``: the broker's search selects on the same classifier and label field
    that the headline reads, so sending a headline taxon condition to it changes
    speed, never the result (decision D17). It names the audit test that shows
    this on a stored capture. ``none``: the broker is left out of discovery by
    class and the reason is shown to the user. ``unqualified_class`` says that
    the route's unqualified ``classification.best.class`` binding is the
    headline classifier's own field, for brokers whose search has no producer
    parameter.
    """
    if not isinstance(route, dict) or route.get("status") not in {"exact", "none"}:
        raise HeadlinePolicyError("discovery must declare status exact or none")
    allowed = {"status", "reason", "audit", "unqualified_class"}
    if set(route) - allowed:
        raise HeadlinePolicyError("unexpected discovery declaration keys")
    if route["status"] == "exact" and (not isinstance(route.get("audit"), str) or not route["audit"].strip()):
        raise HeadlinePolicyError("an exact discovery route names its audit test")
    if route["status"] == "none" and (not isinstance(route.get("reason"), str) or not route["reason"].strip()):
        raise HeadlinePolicyError("a discovery route of status none states its reason")
    if "unqualified_class" in route and type(route["unqualified_class"]) is not bool:
        raise HeadlinePolicyError("discovery unqualified_class must be a boolean")


def validate_policy(policy: Mapping) -> None:
    """Validate the per-classifier vocabulary and explicit headline precedence."""
    if not isinstance(policy, Mapping):
        raise HeadlinePolicyError("classifier inventory must be a mapping")
    required = {"schema_version", "policy_id", "mapping_version", "broker", "origin",
                "sources", "headline", "classifiers"}
    if set(policy) - required - {"note", "audit", "discovery"} or required - set(policy):
        raise HeadlinePolicyError("unexpected or missing classifier inventory keys")
    if "discovery" in policy:
        _validate_discovery(policy["discovery"])
    if "audit" in policy:
        audit = policy["audit"]
        if (not isinstance(audit, dict) or set(audit) != {"listing", "probes"}
            or audit["listing"] is not None and (
                not isinstance(audit["listing"], str) or not audit["listing"].strip())
            or not isinstance(audit["probes"], list)
            or any(not isinstance(value, str) or not value.strip() for value in audit["probes"])
            or len(set(audit["probes"])) != len(audit["probes"])):
            raise HeadlinePolicyError("invalid classifier audit declaration")
    if type(policy["schema_version"]) is not int or policy["schema_version"] != 2:
        raise HeadlinePolicyError("unsupported classifier inventory schema")
    for name in ("policy_id", "mapping_version", "broker", "origin"):
        if not isinstance(policy[name], str) or not policy[name].strip():
            raise HeadlinePolicyError(f"{name} must be a nonempty string")
    if not isinstance(policy["sources"], list) or not policy["sources"] or not all(
        isinstance(s, str) and s.strip() for s in policy["sources"]
    ):
        raise HeadlinePolicyError("inventory requires vocabulary/selection sources")
    if not isinstance(policy["classifiers"], list):
        raise HeadlinePolicyError("classifiers must be a list")
    producers = {}
    nodes = {node["code"]: node for node in load_taxonomy()["nodes"]}
    for method in policy["classifiers"]:
        required_method = {"producer", "kind", "description", "vocabulary", "sentinels"}
        if (not isinstance(method, dict) or required_method - set(method)
            or set(method) - required_method - {
                "versions", "version_rule", "basis", "input_survey_field",
                "latest_observation", "allow_rank_one", "require_best_rank_one", "sources", "citation_sources",
            }):
            raise HeadlinePolicyError("invalid classifier declaration")
        producer = method["producer"]
        if not isinstance(producer, str) or not producer.strip() or producer in producers:
            raise HeadlinePolicyError("duplicate or invalid classifier producer")
        producers[producer] = method
        if not isinstance(method["kind"], str) or method["kind"] not in {
            "model", "contextual", "broker_composite", "conditional_model", "filter_tag", "score_only", "reported",
        }:
            raise HeadlinePolicyError("unknown classifier kind")
        if not isinstance(method["description"], str) or not method["description"].strip():
            raise HeadlinePolicyError("classifier requires a description")
        if "sources" in method and (not isinstance(method["sources"], list) or not method["sources"]
                                   or not all(isinstance(s, str) and s.strip() for s in method["sources"])):
            raise HeadlinePolicyError("classifier sources must be nonempty strings")
        if "version_rule" in method and (
            not isinstance(method["version_rule"], str) or method["version_rule"] not in {"label_contract", "exact"}
        ):
            raise HeadlinePolicyError("unknown version compatibility rule")
        if method.get("version_rule") == "exact" and (
            not isinstance(method.get("versions"), list) or not method["versions"]
            or any(_key(v) is None for v in method["versions"])
        ):
            raise HeadlinePolicyError("exact version rule requires explicit versions")
        if "versions" in method and method.get("version_rule") != "exact":
            raise HeadlinePolicyError("versions require an exact version rule")
        if "basis" in method and (
            not isinstance(method["basis"], str) or method["basis"] not in {"model", "contextual", "broker_composite"}
        ):
            raise HeadlinePolicyError("unknown assessment basis")
        for flag in ("latest_observation", "allow_rank_one", "require_best_rank_one"):
            if flag in method and type(method[flag]) is not bool:
                raise HeadlinePolicyError(f"{flag} must be boolean")
        if "input_survey_field" in method and (
            not isinstance(method["input_survey_field"], str) or not method["input_survey_field"].strip()
        ):
            raise HeadlinePolicyError("input survey field must be a semantic field path")
        if not isinstance(method["vocabulary"], list) or not isinstance(method["sentinels"], list):
            raise HeadlinePolicyError("vocabulary and sentinels must be lists")
        labels = set()
        for row in method["vocabulary"]:
            if (not isinstance(row, dict) or {"label", "scope", "status"} - set(row)
                or set(row) - {"label", "codes", "scope", "status", "subtype", "positive", "within"}
                or ("codes" in row) == ("positive" in row or "within" in row)):
                raise HeadlinePolicyError("invalid vocabulary row")
            key = _key(row["label"])
            if key is None or key in labels:
                raise HeadlinePolicyError("duplicate or invalid vocabulary label")
            labels.add(key)
            if (not isinstance(row["scope"], str) or row["scope"] not in SCOPES
                or not isinstance(row["status"], str) or row["status"] not in STATUSES):
                raise HeadlinePolicyError("invalid vocabulary scope or row status")
            if row["status"] == "catalogue_association" and row["scope"] != "catalogue_association":
                raise HeadlinePolicyError("catalogue row requires catalogue association scope")
            if "codes" not in row:
                if not {"positive", "within"} <= row.keys() or "subtype" in row:
                    raise HeadlinePolicyError("contest requires positive and within, without copied codes")
                if not isinstance(row["label"], str) or not all(
                    part and part.replace("_", "").isalnum() for part in row["label"].split(".")
                ) or len(row["label"].split(".")) != 2:
                    raise HeadlinePolicyError("contest label must name positive.reference")
                if row["label"].endswith(".taxon"):
                    raise HeadlinePolicyError("contest reference cannot use the reserved taxon leaf")
                if row["status"] == "candidate" and row["scope"] != "candidate":
                    raise HeadlinePolicyError("candidate row requires candidate scope")
                for name in ("positive", "within"):
                    codes = row[name]
                    if codes is None and row["status"] == "unreviewed":
                        continue
                    if (not isinstance(codes, list) or not codes or any(
                        type(code) is not int or code not in nodes for code in codes
                    ) or len(set(codes)) != len(codes)):
                        raise HeadlinePolicyError(f"contest {name} must be a nonempty set of dictionary integers")
                    for code in codes:
                        node = nodes[code]
                        if node["name"].endswith("/Other") and node["used_for"] == "unused":
                            raise HeadlinePolicyError("referenced /Other code needs a documented used_for meaning")
                if row["positive"] is not None and row["within"] is not None:
                    positive = set(resolve_taxon_set(row["positive"], taxonomy={"nodes": list(nodes.values())}))
                    within = set(resolve_taxon_set(row["within"], taxonomy={"nodes": list(nodes.values())}))
                    if not positive <= within or positive == within:
                        raise HeadlinePolicyError("contest positive must be within its domain with a nonempty reference")
                continue
            reviewed_source = (row["status"] == "catalogue_association"
                               and method["kind"] in {"reported", "score_only"})
            if row["status"] != "candidate" and not (reviewed_source and row["codes"] is not None):
                if row["codes"] is not None:
                    raise HeadlinePolicyError("unreviewed codes and contextual catalogue codes must be null")
                continue
            if row["status"] == "candidate" and row["scope"] != "candidate":
                raise HeadlinePolicyError("candidate row requires candidate scope")
            codes = row["codes"]
            if not isinstance(codes, list) or not codes or any(
                type(code) is not int or code not in nodes for code in codes
            ) or len(set(codes)) != len(codes):
                raise HeadlinePolicyError("reviewed codes must be a nonempty set of dictionary integers")
            for code in codes:
                node = nodes[code]
                if node["name"].endswith("/Other") and node["used_for"] == "unused":
                    raise HeadlinePolicyError("referenced /Other code needs a documented used_for meaning")
        for sentinel in method["sentinels"]:
            key = _key(sentinel)
            if key is None or key in labels:
                raise HeadlinePolicyError("duplicate sentinel or vocabulary/sentinel overlap")
            labels.add(key)
    headline = policy["headline"]
    if (not isinstance(headline, list) or any(not isinstance(p, str) or not p for p in headline)
        or len(set(headline)) != len(headline)):
        raise HeadlinePolicyError("headline must be a duplicate-free producer list")
    for producer in headline:
        method = producers.get(producer)
        if method is None:
            raise HeadlinePolicyError(f"headline producer {producer!r} is not in the inventory")
        if method["kind"] in {"conditional_model", "filter_tag", "score_only", "reported"}:
            raise HeadlinePolicyError(f"headline producer {producer!r} has a forbidden kind")
        if not any(row["status"] == "candidate" and row.get("codes") for row in method["vocabulary"]):
            raise HeadlinePolicyError(f"headline producer {producer!r} has no reviewed candidate rows")
        if not {"basis", "version_rule"} <= set(method):
            raise HeadlinePolicyError(f"headline producer {producer!r} requires selection rules")


@lru_cache(maxsize=32)
def _cached_policy(path: Path, digest: bytes, content: bytes, taxonomy_key: tuple) -> dict:
    """Revalidate when either the inventory or its taxonomy changes content."""
    policy = safe_load_yaml(content, source=path)
    validate_policy(policy)
    return policy


def load_policy(broker: str, origin: str, *, providers_root: Path = PROVIDERS_ROOT) -> dict:
    """Read packaged, versioned data; no network lookup or mutable remote defaults."""
    if any(not name or not name.replace("_", "").isalnum() for name in (broker, origin)):
        raise HeadlinePolicyError("invalid provider identity")
    path = (providers_root / broker / origin / "classifiers.yaml").resolve()
    try:
        content = path.read_bytes()
        taxonomy_path = (PROVIDERS_ROOT.parent / "semantic_model" / "classification_taxonomy.yaml").resolve()
        taxonomy_key = (taxonomy_path, hashlib.sha256(taxonomy_path.read_bytes()).digest())
        policy = _cached_policy(path, hashlib.sha256(content).digest(), content, taxonomy_key)
    except (OSError, yaml.YAMLError) as exc:
        raise HeadlinePolicyError(f"cannot read headline policy for {broker}/{origin}: {exc}") from exc
    if (policy["broker"], policy["origin"]) != (broker, origin):
        raise HeadlinePolicyError("policy provider identity does not match its location")
    return deepcopy(policy)


def _producer(record: SemanticRecord) -> str | None:
    noun, _, qualifier = record.semantic_type.partition("@")
    return qualifier.partition(":")[0] if noun == "classification" else None


def _outputs(record: SemanticRecord, allow_rank_one: bool, *, require_best_rank_one: bool = False):
    rank = record.get("best.rank")
    if record.get("best.class") is not None and (not require_best_rank_one or type(rank) in (int, float) and rank == 1):
        return [("best", record.get("best.class"))]
    if not allow_rank_one:
        return []
    return [(key[:-6], value) for key, value in record.fields.items()
            if key.startswith("assessment.") and key.endswith(".class") and value is not None
            and type(record.get(key[:-6] + ".rank")) in (int, float)
            and record.get(key[:-6] + ".rank") == 1]


def _observation_time(portfolio: Portfolio, record: SemanticRecord):
    times = {r.get("time.mjd") for r in portfolio.records
             if r.semantic_type.partition("@")[0] == "measurement"
             and record.internal_source is not None and r.internal_source == record.internal_source
             and type(r.get("time.mjd")) in (int, float) and math.isfinite(r.get("time.mjd"))}
    return next(iter(times)) if len(times) == 1 else None


def derive_headline_fields(portfolio: Portfolio, *, broker: str, origin: str,
                           policy: Mapping | None = None) -> dict:
    """Return attributable fields for one broker/survey, leaving all inputs intact.

    ``best.native_class`` preserves the selected native label. Only candidate-scoped
    lookup entries produce ``best.taxon``; catalogue labels carry no proposition.
    Every unavailable/error outcome has an explicit status.
    No probability threshold, cross-method maximum, version ordering or retrieval
    timestamp is used. Label-contract versions with the same label agree and
    retain every reported version.
    """
    policy = load_policy(broker, origin) if policy is None else policy
    validate_policy(policy)
    if (policy["broker"], policy["origin"]) != (broker, origin):
        raise HeadlinePolicyError("wrong policy for requested broker/survey")
    digest = _interpretation_digest(policy, policy["headline"], headline=True)
    result = {"best.policy": policy["policy_id"], "best.mapping_version": policy["mapping_version"],
              "best.policy_digest": digest, "best.status": "missing", "best.broker": broker,
              "best.survey": origin}
    identities = {str(r.get("identity.object_id")) for r in portfolio.records
                  if r.semantic_type.partition(":")[0] == f"summary@{origin}"
                  and r.get("identity.object_id") is not None}
    # Delivery provenance is required. A channel spelling alone cannot prove
    # which survey or physical execution supplied a record.
    inputs = []
    for record in portfolio.records:
        if _producer(record) is None or record.internal_source is None:
            continue
        channel = record.semantic_type.partition(":")[2]
        if channel and channel != broker:
            continue
        execution = portfolio.execution(record.internal_source.internal_execution_id)
        if execution is not None and (execution.broker, execution.origin) == (broker, origin):
            inputs.append(record)
    result["best.input_record_ids"] = tuple(sorted(r.internal_record_id.value for r in inputs))
    if not policy["headline"]:
        return dict(result, **{"best.status": "headline_unresolved"})
    if len(identities) != 1:
        return dict(result, **{"best.status": "identity_unresolved"})
    result["best.object_id"] = next(iter(identities))
    for producer in policy["headline"]:
        method = next(item for item in policy["classifiers"] if item["producer"] == producer)
        records = [r for r in inputs if _producer(r) == method["producer"]]
        candidates = [(r, output, label) for r in records
                      for output, label in _outputs(r, method.get("allow_rank_one", False),
                                                    require_best_rank_one=method.get("require_best_rank_one", False))]
        if not candidates:
            continue
        result.update({"best.source_method": method["producer"], "best.basis": method["basis"]})
        result["best.considered_record_ids"] = tuple(sorted({r.internal_record_id.value for r, _, _ in candidates}))
        # A present but incompatible preferred method does not silently fall back.
        if field := method.get("input_survey_field"):
            if any(r.get(field) != origin for r, _, _ in candidates):
                return dict(result, **{"best.status": "input_scope_unresolved"})
        if method["version_rule"] == "exact":
            supported = [item for item in candidates
                         if _key(item[0].get("provenance.producer.version")) in {_key(v) for v in method["versions"]}]
            if not supported:
                return dict(result, **{"best.status": "unsupported_version"})
            candidates = supported
        result["best.eligible_record_ids"] = tuple(sorted({r.internal_record_id.value for r, _, _ in candidates}))
        # A broker's selected summary takes precedence over its probability table.
        selected = [item for item in candidates if item[1] == "best"]
        if selected:
            candidates = selected
        if method.get("latest_observation") and len(candidates) > 1:
            dated = [(_observation_time(portfolio, item[0]), item) for item in candidates]
            if any(time is None for time, _ in dated):
                return dict(result, **{"best.status": "observation_order_unresolved"})
            latest = max(time for time, _ in dated)
            candidates = [item for time, item in dated if time == latest]
            result["best.observation_mjd"] = latest
        signatures = {(_key(label), _key(r.get("provenance.producer.version"))
                       if method["version_rule"] == "exact" else None)
                      for r, _, label in candidates}
        if len(signatures) != 1:
            return dict(result, **{"best.status": "conflict"})
        record, output, label = candidates[0]
        result.update({"best.native_class": label, "best.source_version": record.get("provenance.producer.version"),
                       "best.selected_record_ids": tuple(sorted({r.internal_record_id.value for r, _, _ in candidates})),
                       "best.source_output": output})
        versions = {_key(r.get("provenance.producer.version")) for r, _, _ in candidates}
        if method["version_rule"] == "label_contract" and len(versions) > 1:
            # Missing versions remain explicit rather than inventing a model version.
            result["best.source_version"] = tuple(sorted(
                "null" if version is None else version for version in versions))
        # Do not select one metric among duplicate label witnesses.
        for metric in ("probability", "score"):
            values = {_key(r.get(path + "." + metric)) for r, path, _ in candidates}
            value = record.get(output + "." + metric)
            if len(values) == 1 and type(value) in (int, float) and math.isfinite(value):
                result["best.native_" + metric] = value
        return _translate_label(result, method, label)
    return result
