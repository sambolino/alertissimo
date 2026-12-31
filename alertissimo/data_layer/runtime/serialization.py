"""Stable, browser-friendly serialization for semantic portfolios."""

from __future__ import annotations

import csv
from io import StringIO
import json
from pathlib import Path
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from hashlib import sha256
from typing import Any
from urllib.parse import quote

from alertissimo.data_layer.execution.models import SkyMapComputation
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


def execution_to_dict(execution: InternalExecutionProvenance) -> dict[str, Any]:
    """Return an execution receipt's metadata without the physical payload."""
    return {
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
    }


def portfolio_to_dict(portfolio: Portfolio) -> dict[str, Any]:
    """Return a deterministic plain-data representation without provider payloads."""
    executions = [execution_to_dict(execution) for execution in portfolio.executions]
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


def _omit_inline_skymaps(value):
    if isinstance(value, dict):
        semantic_type = value.get("semantic_type")
        if isinstance(semantic_type, str) and semantic_type.startswith("data_product@"):
            fields = value.get("fields", {})
            if fields.get("type") == "skymap":
                fields.pop("payload", None)
        for item in value.values():
            _omit_inline_skymaps(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _omit_inline_skymaps(item)
    return value


def _export_json(results, portfolios, batch):
    documents = []
    for result in results:
        document = _omit_inline_skymaps(result.to_dict())
        receipts = (execution.execution_provenance for step in result.staged.execution.steps
                    for execution in step.executions)
        document["citations"] = json.loads(format_run_citations(
            receipts, format="json", skymap_computations=delivery_skymap_computations((result,)),
        ))
        documents.append(document)
    document = documents[0] if len(documents) == 1 else {"runs": documents}
    if batch is not None:
        document["batch"] = {"start_utc": batch.start.isoformat(), "end_utc": batch.end.isoformat(),
                             "warnings": batch.warnings}
        if batch.topic_receipt is not None:
            document["batch"]["topic_receipt"] = execution_to_dict(batch.topic_receipt.execution_provenance)
            document["citations"] = json.loads(format_run_citations(
                delivery_receipts(results, batch.topic_receipt), format="json",
                skymap_computations=delivery_skymap_computations(results),
            ))
    return json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _export_jsonl(results, portfolios, batch):
    return "".join(json.dumps(_omit_inline_skymaps(portfolio_to_dict(portfolio)), ensure_ascii=False, allow_nan=False) + "\n"
                   for portfolio in portfolios)


def _export_identity(portfolio):
    from alertissimo.orchestration.normalization.models import summary_object_identity

    identity = summary_object_identity(portfolio)
    if identity is None:
        raise ValueError("table export requires one survey and object ID per portfolio")
    return identity


def _export_positions(portfolio, identity):
    origin, oid = identity
    positions = set()
    for record in portfolio.records:
        if (not record.semantic_type.startswith(f"summary@{origin}:")
            or str(record.get("identity.object_id")) != oid):
            continue
        ra, dec = record.get("position.ra"), record.get("position.dec")
        if type(ra) in (int, float) and type(dec) in (int, float) and 0 <= ra < 360 and -90 <= dec <= 90:
            positions.add((ra, dec))
    return sorted(positions)


def _export_path_values(fields, path):
    """Project a dotted field through record fields and delivered array elements."""
    if not path:
        yield True
        return
    if path in fields:
        yield fields[path]
        return
    parts = path.split(".")
    for key, value in fields.items():
        prefix = key.split(".")
        if len(prefix) > len(parts) or any(
            part != actual and not part.startswith("{") for part, actual in zip(parts, prefix)
        ):
            continue
        tail = ".".join(parts[len(prefix):])
        if not tail:
            yield value
        elif isinstance(value, Mapping):
            yield from _export_path_values(value, tail)
        elif isinstance(value, (tuple, list)):
            for element in value:
                if isinstance(element, Mapping):
                    yield from _export_path_values(element, tail)


def _export_references(results):
    from alertissimo.orchestration.ir.steps import ConfirmStep, EnrichStep, PruneStep, RetrievePopulationStep
    from alertissimo.orchestration.ir.predicates import iter_semantic_references

    references = set()
    for result in results:
        for step in result.workflow.steps:
            if isinstance(step, (RetrievePopulationStep, EnrichStep, PruneStep, ConfirmStep)) and step.condition is not None:
                references.update(iter_semantic_references(step.condition))
        references.update(key.reference for key in result.view.order_by or ())
    return sorted(references, key=lambda ref: (ref.qualified_record_type, ref.field_path))


_BASE_COLUMNS = ("survey", "object_id", "ra", "dec")


def _export_column(record_type, reference):
    return f"{record_type}.{reference.field_path}" if reference.field_path else record_type


def _export_fields(portfolio, references):
    from alertissimo.orchestration.normalization.models import qualified_record_type
    from alertissimo.orchestration.normalization.predicate import _record_matches

    for record in portfolio.records:
        qualifier = qualified_record_type(record, portfolio)
        for reference in references:
            if _record_matches(record, reference, portfolio):
                yield _export_column(qualifier, reference), record, reference.field_path


def _export_table(results, portfolios):
    references = _export_references(results)
    columns = {_export_column(ref.qualified_record_type, ref)
               for ref in references if ref.producer and ref.channel}
    # Earlier views and folded conditions establish columns even for an empty table.
    for result in results:
        for step in result.result.steps:
            for portfolio in step.portfolios:
                columns.update(name for name, _, _ in _export_fields(portfolio, references))
            for record_type in step.record_types_before_filter:
                family_and_producer, _, channel = record_type.partition(":")
                family, _, producer = family_and_producer.partition("@")
                columns.update(
                    _export_column(record_type, ref) for ref in references
                    if ref.semantic_type == family
                    and ref.producer in (None, producer) and ref.channel in (None, channel)
                )

    rows = []
    for portfolio in portfolios:
        identity = _export_identity(portfolio)
        positions = _export_positions(portfolio, identity)
        ra, dec = None, None
        if len(positions) == 1:
            ra, dec = positions[0]
        elif positions:
            ra, dec = map(list, zip(*positions))
        row = dict(zip(_BASE_COLUMNS, (*identity, ra, dec), strict=True))
        collected = {}
        for name, record, path in _export_fields(portfolio, references):
            values = collected.setdefault(name, {})
            for value in _export_path_values(record.fields, path):
                if value is not None:
                    plain = _plain(value)
                    values[json.dumps(plain, sort_keys=True, allow_nan=False)] = plain
        for name, unique in collected.items():
            values = list(unique.values())
            row[name] = values[0] if len(values) == 1 else values or None
        rows.append(row)
    return (*_BASE_COLUMNS, *sorted(columns)), rows


def _table_cell(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False) if isinstance(value, (dict, list)) else value


def _export_csv(results, portfolios, batch):
    columns, rows = _export_table(results, portfolios)
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([_table_cell(row.get(name)) for name in columns] for row in rows)
    return output.getvalue()


def _export_ecsv(results, portfolios, batch):
    from astropy import units as u
    from astropy.table import MaskedColumn, Table
    from alertissimo.orchestration.ir.predicates import _collection_paths

    columns, rows = _export_table(results, portfolios)
    ontology = _collection_paths()
    table = Table()
    declared_units = {}
    for name in columns:
        unit = "deg" if name in {"ra", "dec"} else ontology.field_unit(name)
        values = [_table_cell(row.get(name)) for row in rows]
        valid = [value for value in values if value is not None]
        if valid and all(type(value) is bool for value in valid):
            fill = False
        elif valid and all(type(value) in (int, float) for value in valid):
            fill = 0
        else:
            fill = ""
            values = [str(value) if value is not None else None for value in values]
        table.add_column(MaskedColumn([fill if value is None else value for value in values], name=name,
                                      mask=[value is None for value in values]))
        if unit is not None:
            table[name].unit = u.Unit(unit, parse_strict="silent")
            declared_units[name] = unit
    if declared_units:
        table.meta["ontology_units"] = declared_units
    output = StringIO()
    table.write(output, format="ascii.ecsv")
    return output.getvalue()


def _export_watchlist(results, portfolios, batch):
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    seen_ids = set()
    for portfolio in portfolios:
        identity = _export_identity(portfolio)
        positions = _export_positions(portfolio, identity)
        oid = identity[1]
        if len(positions) != 1:
            raise ValueError(f"watchlist CSV requires one unambiguous sky position for {identity[0]}/{oid}")
        if oid in seen_ids or any(char in oid for char in ",|\r\n"):
            raise ValueError(f"watchlist CSV requires a unique source ID without delimiters for {identity[0]}/{oid}")
        seen_ids.add(oid)
        writer.writerow((*positions[0], oid, 2))
    return output.getvalue()


EXPORT_FORMATS = {
    "json": ("alertissimo.json", _export_json),
    "jsonl": ("alertissimo.jsonl", _export_jsonl),
    "csv": ("alertissimo.csv", _export_csv),
    "ecsv": ("alertissimo.ecsv", _export_ecsv),
    "watchlist-csv": ("alertissimo-watchlist.csv", _export_watchlist),
}


def export_path(action) -> Path:
    """Resolve an explicit or format-default export destination."""
    return Path(action.destination or EXPORT_FORMATS[action.format][0]).expanduser().resolve()


def render_export(format, results, portfolios, *, batch=None):
    return EXPORT_FORMATS[format][1](results, portfolios, batch)


_EMAIL_MAX_OBJECTS = 25
_BROKER_OBJECT_PAGES = {
    ("alerce", "ztf"): "https://alerce.online/object/{oid}",
    ("alerce", "lsst"): "https://lsst.alerce.online/object/{oid}?survey=lsst",
    ("fink", "ztf"): "https://ztf.fink-portal.org/{oid}",
    ("fink", "lsst"): "https://lsst.fink-portal.org/{oid}",
    ("lasair", "ztf"): "https://lasair-ztf.lsst.ac.uk/objects/{oid}/",
    ("lasair", "lsst"): "https://lasair.lsst.ac.uk/objects/{oid}/",
}


def _broker_object_links(portfolio, survey, oid):
    encoded_id = quote(oid, safe="")
    brokers = sorted({receipt.broker for receipt in portfolio.executions if receipt.origin == survey})
    for broker in brokers:
        page = _BROKER_OBJECT_PAGES.get((broker, survey))
        if page is not None:
            yield broker, page.format(oid=encoded_id)
        elif broker == "antares":
            locus = next((value for record in portfolio.records
                          if record.semantic_type == f"summary@{survey}:antares"
                          and (value := record.get("identity.antares_locus_id"))), None)
            path = quote(str(locus), safe="") if locus else f"lookup/{encoded_id}"
            yield broker, f"https://antares.noirlab.edu/loci/{path}"


def delivery_receipts(results, topic_receipt=None):
    if topic_receipt is not None:
        yield topic_receipt.execution_provenance
    for result in results:
        for step in result.staged.execution.steps:
            yield from (entry.execution_provenance for entry in step.executions)


def delivery_skymap_computations(results):
    for result in results:
        for step in result.run.steps:
            yield from step.skymap_computations


def format_email_digest(results, portfolios, *, name, end, start=None, topic_receipt=None, warnings=()):
    """Render the final semantic view, capped at the first 25 objects."""
    included = portfolios[:_EMAIL_MAX_OBJECTS]
    columns, rows = _export_table(results, included)
    window = (f"Batch (UTC): {start.isoformat()} to {end.isoformat()}" if start is not None
              else f"Run completed (UTC): {end.isoformat()}")
    lines = [f"Program: {name}", window, f"Objects: {len(portfolios)}", ""]
    for portfolio, row in zip(included, rows, strict=True):
        survey, oid = row["survey"], row["object_id"]
        lines.append(f"{survey.upper()} {oid}")
        if row["ra"] is not None and row["dec"] is not None:
            lines.append(f"  RA, Dec (deg): {_table_cell(row['ra'])}, {_table_cell(row['dec'])}")
        else:
            lines.append("  Position: unavailable")
        for column in columns[len(_BASE_COLUMNS):]:
            if (value := row.get(column)) is not None:
                lines.append(f"  {column}: {_table_cell(value)}")
        lines.extend(f"  {broker}: {url}" for broker, url in _broker_object_links(portfolio, survey, oid))
        lines.append("")
    if remaining := len(portfolios) - len(included):
        lines.extend((f"{remaining} additional objects omitted.", ""))
    if warnings:
        lines.extend(("Warnings", *warnings, ""))
    lines.extend(("Citations", format_run_citations(delivery_receipts(results, topic_receipt), format="text",
                                                    skymap_computations=delivery_skymap_computations(results))))
    return "\n".join(lines)


CITATIONS_PATH = SEMANTIC_MODEL_ROOT / "citations.yaml"
CITATION_GROUPS = {
    "software": "Alertissimo",
    "surveys": "Surveys", "brokers": "Brokers", "services": "Services and software",
    "catalogues": "Catalogues", "classifiers": "Classifiers",
    "detectors": "Gravitational-wave detectors", "skymap_producers": "Sky-map producers",
}
SKYMAP_SERVICES = frozenset({"astropy_healpix", "healpix"})


def format_run_citations(receipts: Iterable[InternalExecutionProvenance], *, format: str,
                         skymap_computations: Iterable[SkyMapComputation] = ()) -> str:
    """Credit answered routes and recorded local work without reading result records."""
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
    topic_routes = sorted({f"{receipt.broker}/{receipt.origin}/{receipt.endpoint}"
                           for receipt in answered if receipt.transport == "kafka"})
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

    computations = set(skymap_computations)
    for receipt in answered:
        if receipt.origin != "lvk":
            continue
        subjects["detectors"].update(code for code in receipt.params.get("lvk_instruments", ())
                                     if code in registry["detectors"])
        computations.update(SkyMapComputation(**item) for item in receipt.params.get("skymap_computations", ()))

    if computations:
        subjects["services"].update(SKYMAP_SERVICES)
    for computation in computations:
        if computation.operation in {"credible_level", "cone_cover"} and computation.map_name:
            producer = computation.map_name.partition(".")[0].lower()
            if producer in registry["skymap_producers"]:
                subjects["skymap_producers"].add(producer)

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
            **({"skymap_computations": [
                asdict(item) for item in sorted(computations,
                    key=lambda item: (item.operation, item.map_name or "", item.map_checksum or ""))
            ]} if computations else {}),
            "groups": groups,
            "references": selected,
        }, ensure_ascii=False, indent=2)

    digest_line = f"Citation registry SHA-256: {registry_digest}"
    if format == "bibtex":
        routes_comment = "".join(f"% Native discovery route: {route}\n" for route in native_routes)
        routes_comment += "".join(f"% Kafka discovery route: {route}\n" for route in topic_routes)
        return routes_comment + _run_citations_bibtex(groups, selected, digest_line)
    lines = [digest_line]
    if native_routes:
        lines.extend(("", "Native discovery routes"))
        lines.extend(f"- {route}" for route in native_routes)
    if topic_routes:
        lines.extend(("", "Kafka discovery routes"))
        lines.extend(f"- {route}" for route in topic_routes)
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
                corporate_author = fields.pop("corporate_author", False)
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
                    if corporate_author and field == "author":
                        rendered = "{" + rendered + "}"
                    lines.append(f"  {field} = {{{rendered}}},")
                lines.extend(("}", ""))
    return "\n".join(lines).rstrip() + "\n"
