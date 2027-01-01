#!/usr/bin/env python3
"""Audit classifier drift; --dry-run reports only, --publish writes review artifacts.

Only this scheduled/manual tool contacts providers. Probe calls use existing
classification recipes. Partial probe samples never prove a removal. Unknown
classifier kinds need human review; no scientific meaning is inferred from names.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import yaml

from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.runtime import safe_load_yaml
from alertissimo.data_layer.runtime.classification_headline import load_policy, load_taxonomy, validate_policy
from alertissimo.data_layer.runtime.record_builder import _semantic_identifier
from alertissimo.data_layer.transforms.temporal import _bundled_leap_seconds

from scripts.provider_limits import STATE as LIMIT_STATE, availability_runs, declared_limits, limit_attempt

ROOT = Path(__file__).resolve().parents[1]
TITLE = "Classifier drift audit"
AUDIT_DOCS_CHECK = (
    "Before merging, run or approve the Documentation pages workflow on this draft branch "
    "and verify that it passes."
)
LIMIT_AUDIT_BRANCH = "audit/provider-limits"
ELIGIBLE_KINDS = {"model", "contextual", "broker_composite"}
PENDING_START = "<!-- classifier-audit-unresolved\n"
PENDING_END = "\n-->"
ANTARES_LABEL_PROPERTIES = {
    "superphot_plus_class": "superphot_plus",
    "desoto_transient_type": "desoto",
    "anomaly_type": "anomaly_type",
    "anomaly_mask": "anomaly_mask",
}


def mapping_outputs(broker, origin, providers_root=PROVIDERS_ROOT):
    """Inventory owners of mapped fields, including embedded Fink assessments."""
    path = providers_root / broker / origin / "mappings.yaml"
    mappings = safe_load_yaml(path.read_bytes(), source=path)["mappings"]
    outputs = {}
    for semantic, refs in mappings.items():
        record, _, field = semantic.partition(".")
        if record.startswith('summary@') and field.startswith('feature.'):
            # These native diagnostics moved out of classification. Acknowledge
            # their wire fields without rediscovering ELEPHANT as a classifier.
            for ref in refs:
                outputs.setdefault(ref.split('#', 1)[1], set())
            continue
        if not record.startswith("classification@"):
            continue
        if field.startswith('provenance.'):
            continue
        producer = record.partition("@")[2].partition(":")[0]
        if "{" in producer:
            continue
        if broker == "fink" and producer == "fink" and field.startswith("assessment."):
            producer = field.split(".")[1]
        for ref in refs:
            raw = ref.split("#", 1)[1]
            outputs.setdefault(raw, set()).add((_semantic_identifier(producer), field.endswith(".class")))
    return outputs


def native_outputs(broker, origin, value, mapped):
    """Read captured native label sources without executing provider/normalizer code."""
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from native_outputs(broker, origin, item, mapped)
    elif isinstance(value, dict):
        if broker == "alerce":
            producer = value.get("classifier_name", value.get("classifier"))
            if isinstance(producer, str):
                yield _semantic_identifier(producer), value.get("class_name", value.get("class"))
        elif broker == "fink":
            for raw, item in value.items():
                if raw.startswith(("f:clf_", "d:rf_", "d:snn_")):
                    assert raw in mapped, ("new unmapped Fink classifier output", raw)
                for producer, is_label in mapped.get(raw, ()):
                    if item is not None:
                        yield producer, item if is_label else None
        elif broker == "lasair":
            sherlock = value.get("sherlock")
            if isinstance(sherlock, dict):
                yield "sherlock", sherlock.get("classification")
            if "objectId" in value and value.get("classification") is not None:
                yield "sherlock", value["classification"]
            if value.get("sherlock_classification") is not None:
                yield "sherlock", value["sherlock_classification"]
            classifications = value.get("classifications")
            if isinstance(classifications, dict):
                for output in classifications.values():
                    if isinstance(output, list) and output:
                        yield "sherlock", output[0]
            if isinstance(value.get("TNS"), dict):
                yield "tns", value["TNS"].get("type")
            annotations = value.get("annotations")
            if isinstance(annotations, list):
                for annotation in annotations:
                    if isinstance(annotation, dict) and isinstance(annotation.get("topic"), str):
                        label = annotation.get("classification")
                        # Some annotation APIs call a numeric score classification.
                        # Keep source identity; do not enumerate score values as labels.
                        try:
                            numeric = not isinstance(label, bool) and math.isfinite(float(label))
                        except (TypeError, ValueError, OverflowError):
                            numeric = False
                        yield annotation["topic"], None if numeric else label
        elif broker == "antares":
            for raw, producer in ANTARES_LABEL_PROPERTIES.items():
                if value.get(raw) is not None:
                    yield producer, value[raw]
            if value.get("anomaly_score") is not None:
                for producer, _ in mapped.get("properties.anomaly_score", (("anomaly_score", False),)):
                    yield producer, None
            if value.get("ztf_classtar") is not None:
                for producer, _ in mapped.get("properties.ztf_classtar", ()):
                    yield producer, None
            if isinstance(value.get("tags"), list):
                for tag in value["tags"]:
                    if isinstance(tag, str):
                        yield "tags", tag
        for item in value.values():
            yield from native_outputs(broker, origin, item, mapped)


def key(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("labels and versions must be finite scalars")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("labels and versions must be finite scalars")
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def add(observed, producer, label=None, version=None, kind=None):
    producer = _semantic_identifier(producer)
    item = observed.setdefault(producer, {"labels": {}, "versions": {}, "kind": None})
    if label is not None:
        item["labels"][key(label)] = label
    if version is not None:
        item["versions"][key(version)] = version
    if kind is not None:
        if item["kind"] not in (None, kind):
            raise ValueError("conflicting classifier kinds")
        item["kind"] = kind


def observe_probe(broker, origin, payload, mapped):
    if broker == "antares" and payload is not None and not isinstance(payload, (dict, list, tuple)):
        # Official client Locus models expose these supplied attributes. Do not
        # touch lazy alerts/catalogue getters just to inspect classifier outputs.
        from alertissimo.data_layer.runtime.payload_paths import extract_raw_field, RawFieldMissing
        supplied = {}
        for field in ("properties", "tags"):
            try:
                supplied[field] = extract_raw_field(payload, field)
            except RawFieldMissing:
                pass
        if not supplied:
            raise ValueError("unsupported ANTARES probe payload")
        payload = supplied
    observed = {}
    # The frozen-fixture reader remains strict about unmapped Fink outputs.
    # In live audits report these raw source names instead of losing the probe.
    def inspect(value):
        if isinstance(value, (list, tuple)):
            for row in value:
                inspect(row)
        elif isinstance(value, dict):
            producer = value.get("classifier_name", value.get("classifier"))
            if isinstance(producer, str):
                add(observed, producer, value.get("class_name", value.get("class")),
                    value.get("classifier_version", value.get("version")), value.get("kind"))
            if broker == "antares":
                # Discover new property-based classifier labels without guessing
                # a general/conditional kind. Restrict this to explicit label fields.
                properties = value.get("properties")
                if isinstance(properties, dict):
                    for raw, output in properties.items():
                        for suffix in ("_class", "_classification", "_type"):
                            if (raw.endswith(suffix) and "properties." + raw not in mapped
                                and output is not None and isinstance(output, (str, int, float))):
                                producer = ANTARES_LABEL_PROPERTIES.get(raw, raw.removesuffix(suffix))
                                add(observed, producer, output, properties.get(producer + "_version"))
                                break
            if broker == "fink":
                for raw, output in value.items():
                    if raw.startswith(("f:clf_", "d:rf_", "d:snn_")) and raw not in mapped:
                        # Keep an unresolved upstream field visible, never guess its model or kind.
                        add(observed, raw)
            for row in value.values():
                inspect(row)
    inspect(payload)
    # Use a copy of the source map to acknowledge newly seen Fink fields without
    # classifying numeric scores as labels or suppressing the remaining outputs.
    live_map = dict(mapped)
    def acknowledge(value):
        if isinstance(value, (list, tuple)):
            for row in value:
                acknowledge(row)
        elif isinstance(value, dict):
            for raw, row in value.items():
                if raw.startswith(("f:clf_", "d:rf_", "d:snn_")):
                    live_map.setdefault(raw, set())
                acknowledge(row)
    acknowledge(payload)
    for producer, label in native_outputs(broker, origin, payload, live_map):
        add(observed, producer, label)
    return observed


def parse_listing(broker, payload):
    """Decode only confirmed complete listings; malformed data is a failed listing."""
    observed = {}
    if broker == "alerce":
        if not isinstance(payload, list):
            raise ValueError("expected ALeRCE classifier list")
        for row in payload:
            if (not isinstance(row, dict) or not isinstance(row.get("classifier_name"), str)
                or not isinstance(row.get("classes"), list) or "classifier_version" not in row):
                raise ValueError("malformed ALeRCE classifier listing")
            add(observed, row["classifier_name"], version=row["classifier_version"], kind=row.get("kind"))
            for label in row["classes"]:
                add(observed, row["classifier_name"], label)
        return observed, set(observed), True
    if broker == "fink":
        if not isinstance(payload, dict) or not payload or any(
            not isinstance(labels, list) for labels in payload.values()
        ):
            raise ValueError("expected Fink category-to-label-list mapping")
        add(observed, "fink")
        for labels in payload.values():
            for label in labels:
                add(observed, "fink", label)
        return observed, {"fink"}, False  # Complete composite label list, not a model listing.
    raise ValueError("no confirmed listing decoder")


def merge_observations(target, source):
    for producer, item in source.items():
        add(target, producer, kind=item["kind"])
        target[producer]["labels"].update(item["labels"])
        target[producer]["versions"].update(item["versions"])


def fixture_observations(broker, origin, mapped, root=ROOT):
    observed = {}
    for path in sorted((root / "tests/fixtures" / broker / origin).rglob("*.json")):
        if path.name.endswith(".request.json"):
            continue
        try:
            payload = json.loads(path.read_text())
        except (ValueError, UnicodeError):
            continue
        merge_observations(observed, observe_probe(broker, origin, payload, mapped))
    return observed


def broad_codes(codes, taxonomy):
    """Keep the first split below Variable (2200/2300), otherwise root branches."""
    from alertissimo.data_layer.runtime.classification_headline import resolve_taxon_set

    parents = {node["code"]: node["parent"] for node in taxonomy["nodes"]}
    branches = set()
    for code in resolve_taxon_set(tuple(codes), taxonomy=taxonomy) if codes else ():
        while parents[code] not in (None, 2000):
            code = parents[code]
        branches.add(code)
    return branches


def compare(policy, observed, *, listed=None, complete_models=False, baseline=None, failures=(), probed=None, advertised=None):
    """Pure snapshot diff. Only successful complete listings establish removals."""
    inventory = {m["producer"]: m for m in policy["classifiers"]}
    baseline = baseline or {}
    listed = listed or {}
    probed = observed if probed is None else probed
    findings, additions, suggestions = [], {}, []
    # Matched-source vocabularies come from the crossmatch service, not the
    # broker's model listing. Exclude declarations with exclusively that scope.
    model_names = {producer for producer, method in inventory.items()
                   if not method["vocabulary"] or any(
                       row["scope"] != "catalogue_association" for row in method["vocabulary"]
                   )}
    missing = model_names - set(listed) if complete_models else set()
    for producer in sorted(set(inventory) | set(observed)):
        method, item = inventory.get(producer), observed.get(producer)
        prefix = "URGENT: " if producer in policy["headline"] else ""
        if producer in missing:
            findings.append(f"{prefix}classifier missing from complete listing: {producer}")
        if item is None:
            continue
        declared = ({key(row["label"]) for row in method["vocabulary"]}
                    | {key(value) for value in method["sentinels"]}) if method else set()
        new = {k: v for k, v in item["labels"].items() if k not in declared}
        if method is None:
            findings.append(f"new classifier/source: {producer}")
        if new:
            findings.append(f"new labels for {producer}: " + ", ".join(sorted(new)))
        if new or method is None:
            additions[producer] = {**deepcopy(item), "labels": new}
        if producer in listed and method is not None:
            # Inventories can intentionally include accepted aliases absent from
            # a listing (Fink's bare catalogue labels). Compare advertised labels
            # against the frozen complete listing when one has been captured.
            expected = advertised[producer]["labels"].keys() if advertised is not None and producer in advertised else declared
            removed = expected - listed[producer]["labels"].keys()
            if removed:
                findings.append(f"labels absent from complete listing for {producer}: " + ", ".join(sorted(removed)))
        known_versions = {key(v) for v in (method or {}).get("versions", [])}
        known_versions.update(baseline.get(producer, {}).get("versions", {}))
        versions = item["versions"].keys() - known_versions
        if versions:
            findings.append(f"new version strings for {producer}: " + ", ".join(sorted(versions)))
    for producer in policy["headline"]:
        if not probed.get(producer, {}).get("labels"):
            findings.append(f"URGENT: headline method missing or emitting no labels: {producer}")
    if not policy["headline"] or set(policy["headline"]) & missing or any(
        not probed.get(p, {}).get("labels") for p in policy["headline"]
    ):
        for producer, item in sorted(observed.items()):
            method = inventory.get(producer)
            kind = method["kind"] if method else item["kind"]
            unknown_kind = method is None and kind not in {
                "model", "contextual", "broker_composite", "conditional_model", "filter_tag", "score_only", "reported",
            }
            if kind not in ELIGIBLE_KINDS and not unknown_kind:
                continue
            reviewed = {code for row in (method or {}).get("vocabulary", [])
                        if row["status"] == "candidate" for code in row.get("codes") or ()}
            if len(broad_codes(reviewed, load_taxonomy())) >= 2 or (not reviewed and len(item["labels"]) >= 3):
                suggestions.append(producer)
                findings.append(f"possible headline for {policy['broker']}/{policy['origin']}: {producer} ("
                                + ("kind unknown, needs review" if unknown_kind else "manual review only") + ")")
    findings.extend(f"failed probe/listing: {failure}" for failure in failures)
    return {"findings": findings, "additions": additions, "suggestions": suggestions}


def candidate_policy(policy, additions):
    """Add non-voting rows only. Never edit/remove reviewed content or headline."""
    updated, unresolved = deepcopy(policy), []
    methods = {m["producer"]: m for m in updated["classifiers"]}
    for producer, item in sorted(additions.items()):
        method = methods.get(producer)
        if method is None:
            # A native classifier name alone cannot establish general/conditional kind.
            if item["kind"] not in {"model", "contextual", "broker_composite", "conditional_model", "filter_tag", "score_only", "reported"}:
                unresolved.append(producer)
                continue
            method = {"producer": producer, "kind": item["kind"],
                      "description": "Discovered by classifier audit; upstream kind supplied, scientific meaning unreviewed.",
                      "vocabulary": [], "sentinels": []}
            updated["classifiers"].append(method)
            methods[producer] = method
        # Shared YAML anchors must not add this classifier's new label to peers.
        existing = {key(row["label"]) for row in method["vocabulary"]} | {key(v) for v in method["sentinels"]}
        rows = [{"label": label, "codes": None, "scope": "candidate", "status": "unreviewed"}
                for k, label in sorted(item["labels"].items()) if k not in existing]
        method["vocabulary"] = method["vocabulary"] + rows
    validate_policy(updated)
    return updated, unresolved


def _inventory_insertion(source, sequence, rows, *, json_layout):
    """Return a source insertion for the sequence, keeping existing row text."""
    mark = sequence.start_mark
    newline = "\r\n" if "\r\n" in source else "\n"
    if not sequence.flow_style:
        if sequence.value[0].flow_style:
            lines = ["- " + yaml.safe_dump(row, default_flow_style=True, sort_keys=False,
                                          allow_unicode=True, width=float("inf")).strip() for row in rows]
        else:
            lines = yaml.safe_dump(rows, sort_keys=False, allow_unicode=True).splitlines()
        return mark.index - mark.column, "".join(" " * mark.column + line + newline for line in lines)

    start = mark.index + 1
    if not json_layout:
        entries = [yaml.safe_dump(row, default_flow_style=True, sort_keys=False,
                                  allow_unicode=True, width=float("inf")).strip() for row in rows]
        return start, ", ".join(entries) + (", " if sequence.value else "")
    if sequence.value and sequence.value[0].start_mark.line == mark.line:
        return start, ", ".join(json.dumps(row, ensure_ascii=False) for row in rows) + ", "
    if sequence.value:
        first = sequence.value[0].start_mark
        index, indent = first.index - first.column, first.column
    else:
        line = source[mark.index - mark.column:mark.index]
        indent = len(line) - len(line.lstrip()) + 2
        index = start
    encoded = json.dumps(rows, ensure_ascii=False, indent=2).splitlines()[1:-1]
    addition = newline.join(" " * (indent - 2) + line for line in encoded)
    if sequence.value:
        return index, addition + "," + newline
    return index, newline + addition + newline + " " * (indent - 2)


def render_inventory(path, policy, updated):
    """Render additive audit changes while retaining headers, layout and aliases."""
    source = path.read_bytes().decode("utf-8")
    if policy == updated:
        return source

    def child(mapping, key):
        return next(value for name, value in mapping.value if name.value == key)

    document = yaml.compose(source, Loader=yaml.SafeLoader)
    sequence = child(document, "classifiers")
    before, after = policy["classifiers"], updated["classifiers"]
    # Insert before reviewed rows in the document, keeping JSON commas on
    # their original lines. The audit's in-memory inventory still appends.
    new_methods = after[len(before):]
    expected = {**updated, "classifiers": list(new_methods)}
    insertions = []
    if new_methods:
        insertions.append(_inventory_insertion(source, sequence, new_methods,
                                               json_layout=document.flow_style))
    for node, old, new in zip(sequence.value, before, after):
        split = len(old["vocabulary"])
        vocabulary = new["vocabulary"]
        new_labels = vocabulary[split:]
        if new_labels:
            insertions.append(_inventory_insertion(source, child(node, "vocabulary"),
                                                   new_labels,
                                                   json_layout=document.flow_style))
        expected["classifiers"].append({**new, "vocabulary": new_labels + vocabulary[:split]})
    for index, addition in sorted(insertions, reverse=True):
        source = source[:index] + addition + source[index:]
    if safe_load_yaml(source, source=path) != expected:
        raise ValueError(f"{path}: classifier audit can only insert new inventory entries")
    return source


def sherlock_catalogue_findings(origin, payloads, providers_root=PROVIDERS_ROOT):
    """Report native catalogue drift separately from classifier inventories."""
    path = providers_root / "lasair" / origin / "mappings.yaml"
    mappings = safe_load_yaml(path.read_bytes(), source=path)
    known = {label for semantic, transforms in mappings.get("transforms", {}).items()
             if semantic.startswith("crossmatch@") and semantic.endswith(".provenance.producer.id")
             for transform in transforms.values() for label in transform.get("map", {})}
    observed = set()
    def visit(value):
        if isinstance(value, dict):
            label = value.get("catalogue_table_name")
            if isinstance(label, str) and label.strip():
                observed.add(label)
            for child in value.values():
                visit(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                visit(child)
    visit(payloads)
    return [f"new Sherlock catalogue label: {label}; normalizes to unknown, needs mapping review"
            for label in sorted(observed - known)]


def collect(policy, *, executor=None, registry=None, graph=None, pending=None):
    """Return raw observations through existing declarations/recipes; no normalization loss."""
    from alertissimo.data_layer.execution import EndpointRegistry, RegistryEndpointExecutor
    from alertissimo.data_layer.runtime.capability_graph import build_capability_graph
    from alertissimo.orchestration.binding import bind_endpoint_calls
    from alertissimo.orchestration.ir import RetrieveClassificationStep, Source, TargetSelector
    from alertissimo.orchestration.planner import plan_step

    broker, origin = policy["broker"], policy["origin"]
    registry = registry or EndpointRegistry()
    executor = executor or RegistryEndpointExecutor(registry=registry)
    graph = graph or build_capability_graph()
    mapped = mapping_outputs(broker, origin, registry.root)
    observed, probed, listed, failures, empty_probes = {}, {}, {}, [], []
    catalogue_payloads, completed = [], set()
    complete_models = False
    listing = policy["audit"]["listing"]
    if listing:
        try:
            if listing.startswith("/"):
                path = registry.root / broker / origin / "endpoints.yaml"
                document = safe_load_yaml(path.read_bytes(), source=path)
                with urlopen(document["baseurl"].rstrip("/") + listing, timeout=30) as response:
                    payload = json.load(response)
            else:
                payload = executor.execute(broker, origin, listing, {}).payload
            listed, _, complete_models = parse_listing(broker, payload)
            merge_observations(observed, listed)
        except Exception:
            # Transport exceptions may embed headers/tokens or response bodies.
            failures.append("listing unavailable or malformed")
    for object_id in policy["audit"]["probes"]:
        step = RetrieveClassificationStep(sources=[Source(broker=broker, origin=origin)],
                                     target=TargetSelector(ids=[object_id], kind="object"))
        try:
            plans = plan_step(step, graph)
        except Exception:
            failures.append(f"{object_id}: classification recipe unavailable")
            continue
        for plan in plans:
            try:
                for call in bind_endpoint_calls(step, plan, registry):
                    result = executor.execute(broker, origin, plan.endpoint, dict(call.params))
                    catalogue_payloads.append(result.payload)
                    completed.add((plan.endpoint, json.dumps(dict(call.params), sort_keys=True)))
                    values = observe_probe(broker, origin, result.payload, mapped)
                    if not values:
                        empty_probes.append(f"probe emitted no classifier output: {object_id}/{plan.endpoint}")
                    merge_observations(probed, values)
            except Exception:
                failures.append(f"{object_id}/{plan.endpoint}: request or extraction failed")
    if broker == "lasair":
        from alertissimo.orchestration.ir import RetrieveCrossmatchStep
        for object_id in policy["audit"]["probes"]:
            step = RetrieveCrossmatchStep(sources=[Source(broker=broker, origin=origin)],
                                    target=TargetSelector(ids=[object_id], kind="object"))
            try:
                for plan in plan_step(step, graph):
                    for call in bind_endpoint_calls(step, plan, registry):
                        call_key = (plan.endpoint, json.dumps(dict(call.params), sort_keys=True))
                        if call_key not in completed:
                            result = executor.execute(broker, origin, plan.endpoint, dict(call.params))
                            catalogue_payloads.append(result.payload)
                            completed.add(call_key)
            except Exception:
                failures.append(f"{object_id}: Sherlock catalogue probe unavailable")
    merge_observations(observed, probed)
    covered = set(observed)
    # The rolling issue retains unresolved observations even if this week's
    # samples no longer emit them.
    inventory = {m["producer"] for m in policy["classifiers"]}
    carried = {p: item for p, item in (pending or {}).items() if p not in inventory}
    # The previous suffix fallback duplicated the ANTARES/ZTF Inlier verdict as
    # an unknown producer in #425. Retire just that saved duplicate when the
    # admitted anomaly_type source independently supplies the same verdict.
    if ((broker, origin) == ("antares", "ztf") and "anomaly_type" in inventory
        and key("Inlier") in probed.get("anomaly_type", {}).get("labels", {})
        and carried.get("anomaly") == {"labels": {key("Inlier"): "Inlier"}, "versions": {}, "kind": None}):
        del carried["anomaly"]
    merge_observations(observed, carried)
    baseline = fixture_observations(broker, origin, mapped)
    reference = ROOT / "tests/fixtures/classifiers" / f"{broker}_{origin}_listing.json"
    advertised = None
    if reference.is_file():
        advertised, _, _ = parse_listing(broker, json.loads(reference.read_text())["payload"])
        merge_observations(baseline, advertised)
    result = compare(policy, observed, listed=listed, complete_models=complete_models, baseline=baseline,
                     failures=failures, probed=probed, advertised=advertised)
    if broker == "lasair":
        result["findings"].extend(sherlock_catalogue_findings(origin, catalogue_payloads, registry.root))
    updated, unresolved = candidate_policy(policy, result["additions"])
    result["unresolved"] = {p: deepcopy(observed[p]) for p in unresolved}
    result["findings"].extend(f"previously observed; still awaiting kind review: {p}" for p in sorted(carried))
    result["findings"].extend(empty_probes)
    result["findings"].extend(f"kind unresolved; manual review required: {p}" for p in unresolved)
    # Coverage is explicit even without a complete upstream inventory.
    result["coverage"] = (f"listing={listing or 'none (probe-only)'}; probes={', '.join(policy['audit']['probes'])}; "
                          f"not observed={', '.join(sorted({m['producer'] for m in policy['classifiers']} - covered)) or 'none'}")
    return result, updated


# Fixed, dense audit selections. Use a stable object ordering and compare full
# rows: ALeRCE can return multiple classifier rows for a single object.
LIMIT_PAGE_PROBES = {
    ("alerce", "ztf"): {"firstmjd": [59300], "order_by": "firstmjd", "order_mode": "ASC"},
    ("alerce", "lsst"): {"firstmjd": [61230, 61231], "order_by": "oid", "order_mode": "ASC"},
    ("lasair", "ztf"): {"selected": "objectId", "tables": "objects",
                       "conditions": "objectId LIKE 'ZTF20%' ORDER BY objectId"},
    ("lasair", "lsst"): {"selected": "diaObjectId", "tables": "objects",
                        "conditions": "firstDiaSourceMjdTai >= 61230 AND firstDiaSourceMjdTai < 61231 ORDER BY diaObjectId"},
}
LIMIT_RESULT_PROBES = {
    "latests": {"class": "SN candidate", "startdate": "2025-01-01 00:00:00",
                "stopdate": "2026-12-01 00:00:00", "columns": "i:candid"},
    "anomaly": {"start_date": "2025-01-01", "stop_date": "2026-12-01", "columns": "i:candid"},
}


def _limit_probe(route, params, registry, transports):
    """Observe one physical response, before any automated exhaustion checks."""
    from alertissimo.data_layer.execution import RegistryEndpointExecutor

    spec = registry.resolve(route.broker, route.survey, route.route)
    supplied = RegistryEndpointExecutor._validated_params(spec, params)
    headers = RegistryEndpointExecutor._resolved_headers(spec, None)
    result = transports[spec.transport_kind].execute(spec, supplied, headers)
    if result.status_code is not None and result.status_code >= 400:
        raise HTTPError(None, result.status_code, "Unsuccessful probe", None, None)
    return result.payload


def _limit_failure(error):
    from alertissimo.data_layer.execution.transports import http_error_status

    status = http_error_status(error)
    if status is not None:
        return f"HTTP {status}"
    cause = error.reason if isinstance(error, URLError) else error
    if isinstance(cause, TimeoutError):
        return "Timeout"
    return type(error).__name__


def _limit_rows(payload):
    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("limit probe did not return object rows")
    return rows


def _check_page_limit(route, probe):
    from alertissimo.data_layer.execution.transports import http_error_detail

    limit = int(route.value)
    base = LIMIT_PAGE_PROBES[route.broker, route.survey]
    first, second = ({"offset": 0}, {"offset": limit}) if route.parameter == "limit" else ({"page": 1}, {"page": 2})
    left = _limit_rows(probe({**base, **first, route.parameter: limit}))
    right = _limit_rows(probe({**base, **second, route.parameter: limit}))
    left_keys, right_keys = ({json.dumps(row, sort_keys=True) for row in page} for page in (left, right))
    overlap = len(left_keys & right_keys)
    try:
        above = len(_limit_rows(probe({**base, **first, route.parameter: limit + 1})))
    except Exception as error:
        status, detail = http_error_detail(error)
        # Throttling, auth and unrelated rejects are availability failures.
        if status not in (400, 422) or not re.search(rf"\b{re.escape(route.parameter)}\b", detail):
            raise
        above = None
        observation = f"{limit + 1} rejected (HTTP {status})"
    else:
        behaviour = "clamped" if above == limit else "accepted" if above == limit + 1 else "returned"
        observation = f"{limit + 1} {behaviour} ({above} rows)"
    strict_maximum = (route.broker, route.survey) == ("alerce", "lsst")
    expected_above = above in (None, limit) or above == limit + 1 and not strict_maximum
    ok = len(left) == limit and 0 < len(right) <= limit and not overlap and expected_above
    return ("verified" if ok else "drift",
            f"Pages returned {len(left)} and {len(right)} rows with {overlap} overlapping rows. {observation}.")


def _availability_params(route):
    if route.kind == "Scan cap":
        return {"ra": 187.27791596, "dec": 2.05238857, "radius": 5,
                "n": int(route.value), "columns": "i:objectId" if route.survey == "ztf" else "r:diaObjectId"}
    if route.route == "search":
        field, object_id = (("properties.ztf_object_id", "ZTF23aaklqou") if route.survey == "ztf"
                            else ("properties.survey.lsst.dia_object_id", 170587117485817955))
        return {"query": {"query": {"term": {field: object_id}}}}
    from alertissimo.data_layer.transforms.astropy import angle_arcsec, skycoord_icrs_degrees

    return {"center": skycoord_icrs_degrees(ra=187.27791596, dec=2.05238857),
            "radius": angle_arcsec(radius=5)}


def _keep_verified_limits(state, previous):
    """Carry a verification forward from either state format."""
    for key, entry in state.items():
        saved = previous.get(key, {})
        verified = saved.get("last_verified")
        if verified is None and saved.get("status") == "verified":
            verified = {field: saved[field] for field in ("date", "observed")}
        current = entry.get("last_verified")
        if verified and (current is None or verified["date"] > current["date"]):
            entry["last_verified"] = verified


def collect_limits(*, registry=None, transports=None, now=None, previous=None):
    """Measure the declared pages and ceilings and check iterator availability."""
    from alertissimo.data_layer.execution import EndpointRegistry, PythonClientTransport, RestTransport

    registry = registry or EndpointRegistry()
    transports = transports or {"rest": RestTransport(), "python_client": PythonClientTransport()}
    day = (now or datetime.now(timezone.utc)).date().isoformat()
    state = {}
    for route in declared_limits(registry.root):
        if not route.checkable:
            continue
        def probe(params):
            return _limit_probe(route, params, registry, transports)

        try:
            if route.kind == "Page size":
                status, detail = _check_page_limit(route, probe)
            elif route.kind == "Result ceiling":
                size = 3
                named_tag = route.broker == "fink" and route.survey == "lsst" and route.route.startswith("tag_")
                params = {"columns": "r:diaSourceId"} if named_tag else LIMIT_RESULT_PROBES[route.route]
                actual = len(_limit_rows(probe({**params, route.parameter: size})))
                status = "verified" if actual == size else "drift"
                detail = f"Requested {size}, received {actual} alert rows."
                if named_tag and actual < size:
                    status = "not measurable"
                    detail += " Too few tagged rows to check the ceiling."
            else:
                probe(_availability_params(route))
                status, detail = "not measurable", "Availability probe succeeded."
        except Exception as error:
            status = "unavailable" if route.kind in {"Page size", "Result ceiling"} else "not measurable"
            detail = "Probe unavailable."
            entry = {"failure": _limit_failure(error)}
        else:
            entry = {"last_verified": {"date": day, "observed": detail}} if status == "verified" else {}
        state[route.key] = {**entry, "date": day, "status": status, "observed": detail}
    _keep_verified_limits(state, json.loads(LIMIT_STATE.read_text()) if previous is None else previous)
    return state


def render_limit_audit(state):
    lines = ["", "## Provider limits", ""] + [
        f"- {route}: {entry['status']}. {limit_attempt(entry)}" for route, entry in sorted(state.items())
    ]
    lines.extend(
        f"- {route.key}: declared {route.kind.lower()}, {route.value}"
        + (f" ([source]({route.source}))" if route.source else f" (`{route.parameter}` binding)")
        for route in declared_limits() if not route.checkable
    )
    return "\n".join(lines) + "\n"


def limit_files(state):
    if not state:
        return {}
    from scripts import build_docs, provider_limits

    source = "docs/limits.md"
    page = provider_limits.render(state)
    config = build_docs.load_config(build_docs.DEFAULT_CONFIG)
    html = build_docs.build(config, source_overrides={source: page})["limits.html"]
    generated = {"docs/limits-audit.json": json.dumps(state, sort_keys=True, indent=2) + "\n",
                 source: page, "docs/html/limits.html": html}
    return {path: value for path, value in generated.items() if (ROOT / path).read_text() != value}


def render(results):
    lines = ["# Classifier drift audit", "", "Probe absence is not a removal; only complete listings can report removals.",
             "Suggestions need manual review and never change headline selection."]
    for pair, result in sorted(results.items()):
        lines += ["", f"## {pair}", "", result["coverage"], ""]
        suggestions = [finding for finding in result["findings"] if finding.startswith("possible headline for ")]
        changes = [finding for finding in result["findings"] if finding not in suggestions]
        lines += ["- " + finding.replace("\n", " ").replace("\r", " ") for finding in changes] or ["No drift detected."]
        if suggestions:
            lines += ["", "### Headline suggestions", ""]
            lines += ["- " + finding.replace("\n", " ").replace("\r", " ") for finding in suggestions]
    pending = {pair: result["unresolved"] for pair, result in results.items() if result.get("unresolved")}
    if pending:
        # This is audit issue evidence, never a runtime declaration. Escape brackets
        # so an upstream label cannot terminate the HTML comment.
        evidence = json.dumps(pending, sort_keys=True, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")
        lines += ["", PENDING_START + evidence + PENDING_END]
    report = "\n".join(lines) + "\n"
    for name in ("LASAIR_ZTF_TOKEN", "LASAIR_LSST_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        if secret := os.environ.get(name):
            report = report.replace(secret, "<redacted>")
    return report


def gh(*args, input_text=None):
    completed = subprocess.run(["gh", *args], input=input_text, text=True, capture_output=True, check=False)
    if completed.returncode:
        raise RuntimeError("GitHub audit publication failed (credentials and response omitted)")
    return completed.stdout


def _api(repository, path, payload, *, method="POST"):
    return json.loads(gh("api", "--method", method, f"repos/{repository}/{path}", "--input", "-",
                         input_text=json.dumps(payload)))


def _audit_tree(repository, revision, changes):
    blobs = [{"path": path, "mode": "100644", "type": "blob", "content": content}
             for path, content in sorted(changes.items())]
    base = json.loads(gh("api", f"repos/{repository}/git/commits/{revision}"))
    return _api(repository, "git/trees", {"base_tree": base["tree"]["sha"], "tree": blobs})["sha"]


def find_issues(repository):
    issues = json.loads(gh("issue", "list", "--repo", repository, "--state", "all", "--search", TITLE + " in:title", "--json", "number,title,body,state", "--limit", "1000"))
    if len(issues) >= 1000:
        raise ValueError("audit issue lookup limit reached; narrow your search")
    return sorted((item for item in issues if item["title"] == TITLE), key=lambda item: item["number"], reverse=True)[:1]


def pending_observations(issues):
    """Recover unresolved evidence from the rolling issue; malformed state fails visibly."""
    pending = {}
    for issue in issues:
        body = issue.get("body", "")
        if PENDING_START not in body:
            continue
        evidence = body.split(PENDING_START, 1)[1].split(PENDING_END, 1)[0]
        for pair, classifiers in json.loads(evidence).items():
            for producer, item in classifiers.items():
                # Carry observations only, never a kind inferred from issue text.
                add(pending.setdefault(pair, {}), producer)
                for label in item["labels"].values():
                    add(pending[pair], producer, label)
                for version in item["versions"].values():
                    add(pending[pair], producer, version=version)
    return pending


def publish(report, changes, *, repository, revision, now=None, issues=None):
    """One rolling issue and idempotent dated draft PR, via GitHub API (no git pushes)."""
    if not repository.strip() or not revision.strip():
        raise ValueError("publication requires repository and pinned main revision")
    # Resolve the rolling issue before writes; reuse the same read from main.
    matches = find_issues(repository) if issues is None else issues
    with tempfile.TemporaryDirectory(prefix="classifier-audit-") as tmp:
        body = Path(tmp) / "report.md"
        run_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com") + "/" + repository + "/actions/runs/" + os.environ.get("GITHUB_RUN_ID", "local")
        body.write_text(report + "\nSource revision: " + revision + "\nRun: " + run_url + "\n")
        if matches:
            if matches[0].get("state", "OPEN") == "CLOSED":
                gh("issue", "reopen", str(matches[0]["number"]), "--repo", repository)
            gh("issue", "edit", str(matches[0]["number"]), "--repo", repository, "--body-file", str(body))
        else:
            gh("issue", "create", "--repo", repository, "--title", TITLE, "--body-file", str(body))
        if not changes:
            return
        # Include the content hash: retries of the same run reuse exactly one branch/PR.
        day = (now or datetime.now(timezone.utc)).strftime("%Y%m%d")
        digest = hashlib.sha256((revision + json.dumps(changes, sort_keys=True)).encode()).hexdigest()[:12]
        branch = f"audit/classifiers-{day}-{digest}"
        prs = json.loads(gh("pr", "list", "--repo", repository, "--state", "all", "--head", branch, "--json", "number", "--limit", "1000"))
        if len(prs) >= 1000:
            raise ValueError("audit PR lookup limit reached; narrow your search")
        if prs:
            return
        tree = _audit_tree(repository, revision, changes)
        commit = _api(repository, "git/commits",
                      {"message": "Inventory unreviewed classifier drift", "tree": tree, "parents": [revision]})
        # A previous interrupted publication can already have created this exact ref.
        refs = json.loads(gh("api", f"repos/{repository}/git/matching-refs/heads/{branch}"))
        if not any(ref["ref"] == "refs/heads/" + branch for ref in refs):
            _api(repository, "git/refs", {"ref": "refs/heads/" + branch, "sha": commit["sha"]})
        with body.open("a", encoding="utf-8") as stream:
            stream.write("\n" + AUDIT_DOCS_CHECK + "\n")
        gh("pr", "create", "--repo", repository, "--base", "main", "--head", branch,
           "--draft", "--title", "Classifier drift: unreviewed additions " + day, "--body-file", str(body))


def _limit_audit_head(repository):
    ref = f"refs/heads/{LIMIT_AUDIT_BRANCH}"
    refs = json.loads(gh("api", f"repos/{repository}/git/matching-refs/heads/{LIMIT_AUDIT_BRANCH}"))
    return next((item["object"]["sha"] for item in refs if item["ref"] == ref), None)


def published_limit_state(repository):
    previous = _limit_audit_head(repository)
    if not previous:
        return {}
    return json.loads(gh("api", f"repos/{repository}/contents/docs/limits-audit.json?ref={previous}",
                         "-H", "Accept: application/vnd.github.raw+json"))


def publish_limits(changes, *, repository, revision):
    """Update one draft from current main, fast-forwarding its dedicated branch."""
    if not changes:
        return
    if not repository.strip() or not revision.strip():
        raise ValueError("publication requires repository and pinned main revision")
    branch = LIMIT_AUDIT_BRANCH
    ref = f"refs/heads/{branch}"
    previous = _limit_audit_head(repository)
    tree = _audit_tree(repository, revision, changes)
    previous_tree = (json.loads(gh("api", f"repos/{repository}/git/commits/{previous}"))["tree"]["sha"]
                     if previous else None)
    if tree != previous_tree:
        # Preserve the branch history while building the tree on current main.
        parents = list(dict.fromkeys(parent for parent in (revision, previous) if parent))
        commit = _api(repository, "git/commits", {
            "message": "Refresh provider limits audit", "tree": tree, "parents": parents,
        })
        if previous:
            _api(repository, f"git/refs/heads/{branch}", {"sha": commit["sha"], "force": False}, method="PATCH")
        else:
            _api(repository, "git/refs", {"ref": ref, "sha": commit["sha"]})
    prs = json.loads(gh("pr", "list", "--repo", repository, "--state", "open", "--head", branch,
                        "--base", "main", "--json", "number"))
    if not prs:
        gh("pr", "create", "--repo", repository, "--base", "main", "--head", branch, "--draft",
           "--title", "Refresh weekly provider limits audit",
           "--body", "Updates the observed provider limits, the limits reference page, and its generated HTML.\n\n"
                     + AUDIT_DOCS_CHECK)


def leap_second_notice(*, now=None):
    """Report approaching (or passed) bundled expiry without refreshing the table."""
    expiry = _bundled_leap_seconds().expires.to_datetime().date()
    today = (now or datetime.now(timezone.utc)).date()
    if (expiry - today).days <= 60:
        return (f"Leap-second table valid until {expiry.isoformat()}; "
                "update astropy-iers-data before then.")
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report to stdout; no GitHub writes (default)")
    mode.add_argument("--publish", action="store_true", help="publish issue and safe draft additions")
    args = parser.parse_args(argv)
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    issues = find_issues(repository) if args.publish and repository else []
    pending = pending_observations(issues)
    results, changes = {}, {}
    for path in sorted(PROVIDERS_ROOT.glob("*/*/classifiers.yaml")):
        policy = load_policy(path.parent.parent.name, path.parent.name)
        pair = f"{policy['broker']}/{policy['origin']}"
        result, updated = collect(policy, **({"pending": pending[pair]} if pair in pending else {}))
        results[pair] = result
        if updated != policy:
            changes[path.relative_to(ROOT).as_posix()] = render_inventory(path, policy, updated)
    report = render(results)
    notice = leap_second_notice()
    if notice:
        report += "\n" + notice + "\n"
    limits = collect_limits()
    saved = published_limit_state(repository) if limits and args.publish and repository else {}
    if limits:
        _keep_verified_limits(limits, saved)
        report += render_limit_audit(limits)
    print(report)
    if args.publish:
        revision = os.environ.get("GITHUB_SHA", "")
        if notice or any(result["findings"] for result in results.values()) or any(
            entry["status"] == "drift" for entry in limits.values()
        ):
            publish(report, changes, repository=repository, revision=revision, issues=issues)
        # Measured nights travel with a collected limits state; on their own they are already published.
        if limits:
            measured = availability_runs(json.loads(LIMIT_STATE.read_text()), saved)
            generated = limit_files({**limits, **({"data_availability": measured} if measured else {})})
            if generated:
                publish_limits(generated, repository=repository, revision=revision)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
