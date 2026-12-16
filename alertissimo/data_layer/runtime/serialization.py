"""Stable, browser-friendly serialization for semantic portfolios."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from hashlib import sha256
from typing import Any

from alertissimo.data_layer.paths import SEMANTIC_MODEL_ROOT
from alertissimo.data_layer.representations import InternalExecutionProvenance, InternalRecordId, InternalRecordSource, Portfolio


def _plain(value: Any) -> Any:
    """Recursively copy model/audit values into JSON-compatible data.

    Provider Python clients may require native request objects (for example Astropy
    coordinate/angle values). Those objects belong to the physical invocation, but
    exported Portfolio audit data must remain browser/JSON safe. Primitive values
    retain their native JSON types; unrecognized physical objects fall back to their
    stable human-readable string representation.
    """

    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    if hasattr(value, "value") and value.__class__.__name__.startswith("Internal"):
        return value.value
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _source_to_dict(source: InternalRecordSource | None) -> dict[str, Any] | None:
    if source is None:
        return None
    return {
        "internal_execution_id": source.internal_execution_id.value,
        "payload_key": source.payload_key,
        "payload_path": source.payload_path,
        "payload_index": source.payload_index,
    }


def _edge_to_dict(edge) -> dict[str, Any]:
    result = {
        "internal_edge_id": edge.internal_edge_id.value,
        "edge_type": edge.edge_type,
        "fields": _plain(edge.fields),
        "internal_source": _source_to_dict(edge.internal_source),
    }
    if isinstance(edge.subject, InternalRecordId):
        result["subject_record_id"] = edge.subject.value
        result["target_record_id"] = edge.target.value
    else:
        result["subject_portfolio_id"] = edge.subject.value
        result["target_portfolio_id"] = edge.target.value
    return result


def portfolio_to_dict(portfolio: Portfolio) -> dict[str, Any]:
    """Return a deterministic plain-data representation without provider payloads."""
    executions = []
    for execution in portfolio.executions:
        executions.append({
            "internal_execution_id": execution.internal_execution_id.value,
            "broker": execution.broker,
            "origin": execution.origin,
            "endpoint": execution.endpoint,
            "params": _plain(execution.params),
            "status": execution.status,
            "started_at": execution.started_at,
            "finished_at": execution.finished_at,
            "payload_fingerprint": execution.payload_fingerprint,
            "registry_version": execution.registry_version,
            "adapter_version": execution.adapter_version,
            "elapsed_ms": execution.elapsed_ms,
            "transport": execution.transport,
            "method": execution.method,
            "url": execution.url,
            "response_status_code": execution.response_status_code,
            "response_content_type": execution.response_content_type,
            "raw_size_bytes": execution.raw_size_bytes,
        })
    records = [{
        "internal_record_id": record.internal_record_id.value,
        "semantic_type": record.semantic_type,
        "fields": _plain(record.fields),
        "internal_source": _source_to_dict(record.internal_source),
    } for record in portfolio.records]
    edges = [_edge_to_dict(edge) for edge in portfolio.edges]
    return {
        "internal_portfolio_id": portfolio.internal_portfolio_id.value,
        "executions": executions,
        "records": records,
        "edges": edges,
    }


def portfolio_to_json(portfolio: Portfolio, *, indent: int = 2) -> str:
    """Serialize a portfolio as deterministic JSON."""
    return json.dumps(portfolio_to_dict(portfolio), indent=indent, ensure_ascii=False)


CITATIONS_PATH = SEMANTIC_MODEL_ROOT / "citations.yaml"
CITATION_GROUPS = {
    "software": "Alertissimo",
    "surveys": "Surveys", "brokers": "Brokers", "services": "Services and software",
    "catalogues": "Catalogues", "classifiers": "Classifiers",
}


def format_run_citations(receipts: Iterable[InternalExecutionProvenance], *, format: str) -> str:
    """Credit answered endpoint routes, independently of the result view and payloads."""
    from alertissimo.data_layer.execution.registry import endpoint_citation_subjects
    from alertissimo.data_layer.runtime import safe_load_yaml

    if format not in {"text", "bibtex", "json"}:
        raise ValueError("citation format must be text, bibtex or json")
    content = CITATIONS_PATH.read_bytes()
    registry_digest = sha256(content).hexdigest()
    registry = safe_load_yaml(content, source=CITATIONS_PATH)
    answered = tuple(receipt for receipt in receipts if receipt.response_status_code is not None
                     or receipt.status in (None, "success", "succeeded"))
    routes = sorted({(receipt.broker, receipt.origin, receipt.endpoint) for receipt in answered})
    native_routes = sorted({f"{receipt.broker}/{receipt.origin}/{receipt.endpoint}"
                            for receipt in answered if "native_text" in receipt.params})
    subjects: dict[str, set[str]] = {group: set() for group in CITATION_GROUPS}
    subjects["software"].add("alertissimo")  # Every run is an Alertissimo run, answered calls or not.
    pairs = {}
    for broker, origin, endpoint in routes:
        if broker not in registry["brokers"] or origin not in registry["surveys"]:
            raise ValueError(f"citation registry has no broker or survey for {broker}/{origin}")
        subjects["surveys"].add(origin)
        subjects["brokers"].add(broker)
        if (broker, origin) not in pairs:
            pairs[(broker, origin)] = endpoint_citation_subjects(broker, origin)
        for group, keys in pairs[(broker, origin)][endpoint].items():
            subjects[group].update(keys)

    references = registry["references"]
    groups = {}
    for group, keys in subjects.items():
        table = registry["producers" if group in {"catalogues", "classifiers"} else group]
        groups[group] = {key: sorted(table[key]["references"]) for key in sorted(keys) if "none" not in table[key]}
    selected = {key: references[key] for key in sorted({key for group in groups.values()
                                                       for ids in group.values() for key in ids})}
    if format == "json":
        return json.dumps({
            "registry_digest": registry_digest,
            "answered_routes": [{"broker": broker, "origin": origin, "endpoint": endpoint}
                                for broker, origin, endpoint in routes],
            "groups": groups,
            "references": selected,
        }, ensure_ascii=False, indent=2)

    digest_line = f"Citation registry SHA-256: {registry_digest}"
    if format == "bibtex":
        return "".join(f"% Native discovery route: {route}\n" for route in native_routes) + _run_citations_bibtex(
            groups, selected, digest_line)
    lines = [digest_line]
    if native_routes:
        lines.extend(("", "Native discovery routes"))
        lines.extend(f"- {route}" for route in native_routes)
    for group, entries in groups.items():
        if entries:
            lines.extend(("", CITATION_GROUPS[group]))
        for entry, ids in entries.items():
            lines.append(f"- {entry}: {', '.join(ids)}")
    if selected:
        lines.extend(("", "References"))
    for key, reference in selected.items():
        note = " [unverified]" if not reference["verified"] else ""
        lines.append(f"- {key}{note}: {reference['text']}")
        identifiers = reference.get("identifiers", {})
        if identifiers:
            lines.append("  " + ", ".join(f"{kind}: {value}" for kind, value in sorted(identifiers.items())))
        if reference.get("acknowledgement"):
            lines.append(f"  Acknowledgement: {reference['acknowledgement']}")
        if reference.get("citation_page"):
            lines.append(f"  {reference['citation_page']}")
    return "\n".join(lines) + "\n"


def _run_citations_bibtex(groups, references, digest_line):
    escape = str.maketrans({"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}",
                            "&": r"\&", "%": r"\%", "$": r"\$", "_": r"\_", "#": r"\#"})
    lines = [f"% {digest_line}"]
    emitted: set[str] = set()
    for group, entries in groups.items():
        if entries:
            lines.extend(("", f"% {CITATION_GROUPS[group]}"))
        for subject, ids in entries.items():
            lines.append(f"% {subject}: {', '.join(ids)}")
            for key in ids:
                if key in emitted:
                    continue
                emitted.add(key)
                reference = references[key]
                fields = dict(reference["bibtex"])
                kind = fields.pop("entry_type", "misc")
                identifiers = reference.get("identifiers", {})
                if "doi" in identifiers:
                    fields["doi"] = identifiers["doi"]
                if "arxiv" in identifiers:
                    fields.update(eprint=identifiers["arxiv"], archivePrefix="arXiv")
                if "ascl" in identifiers:
                    fields.update(eprint=identifiers["ascl"], archivePrefix="ascl")
                if "ads" in identifiers:
                    fields["adsurl"] = f"https://ui.adsabs.harvard.edu/abs/{identifiers['ads']}/abstract"
                if reference.get("citation_page"):
                    fields["url"] = reference["citation_page"]
                notes = []
                if not reference["verified"]:
                    notes.append("Citation unverified")
                if reference.get("acknowledgement"):
                    notes.append(reference["acknowledgement"])
                if notes:
                    fields["note"] = ". ".join(notes)
                lines.append(f"@{kind}{{{key},")
                for field, value in sorted(fields.items()):
                    rendered = re.sub(r"\s+", " ", str(value))
                    if field not in {"url", "adsurl", "doi"}:
                        rendered = rendered.translate(escape)
                    lines.append(f"  {field} = {{{rendered}}},")
                lines.extend(("}", ""))
    return "\n".join(lines).rstrip() + "\n"
