"""Preserve explicit semantic edges without inferring portfolio relationships."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from hashlib import sha256

from alertissimo.data_layer.representations import (
    InternalEdgeId, InternalRecordId, Portfolio, SemanticEdge, SemanticRecord,
)


def _source_id(value: object) -> str | None:
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return value.lstrip("0") or None
    return None


def build_classification_measurement_edges(
    records: list[SemanticRecord],
    *,
    broker: str,
    origin: str,
    blamed_dia_sources: Mapping[InternalRecordId, object],
) -> tuple[SemanticEdge, ...]:
    """Link native assertions within one execution and object partition."""
    antares_ztf = (broker, origin) == ("antares", "ztf")
    same_row = broker == "fink" or antares_ztf
    if not same_row and not blamed_dia_sources:
        return ()

    measurement_type = f"measurement@{origin}:{broker}"
    by_row = {}
    by_dia_source = {}
    for record in records:
        source = record.internal_source
        if record.semantic_type != measurement_type or source is None:
            continue
        if same_row:
            by_row[source] = record if source not in by_row else None
        elif source.payload_key == "diaSourcesList":
            source_id = _source_id(record.get("identity.source_id"))
            if source_id is not None:
                by_dia_source[source_id] = record if source_id not in by_dia_source else None

    edges = []
    for record in records:
        noun, _, qualifier = record.semantic_type.partition("@")
        if noun != "classification" or record.internal_source is None:
            continue
        producer, _, channel = qualifier.partition(":")
        if same_row:
            if antares_ztf:
                # Locus-filter outputs have locus scope. Only the native
                # SExtractor score describes the alert measurement itself.
                if (producer, channel, record.internal_source.payload_key) != ("sextractor", "antares", "locus_alerts"):
                    continue
            else:
                # The Fink LSST composite label describes the object, including on cone rows.
                if channel not in ("", "fink") or producer == "tns" or (origin == "lsst" and producer == "fink"):
                    continue
            measurement = by_row.get(record.internal_source)
        else:
            blamed = _source_id(blamed_dia_sources.get(record.internal_record_id))
            measurement = by_dia_source.get(blamed)
        if measurement is None:
            continue
        subject = record.internal_record_id
        target = measurement.internal_record_id
        digest = sha256(f"{subject.value}\0{target.value}".encode()).hexdigest()
        edges.append(SemanticEdge(
            InternalEdgeId(f"edge:{digest}"), "--derived_from-->", subject, target,
            internal_source=record.internal_source,
        ))
    return tuple(edges)


def connect_portfolio_records(
    portfolio: Portfolio,
    *,
    edge_id_factory: Callable[[], InternalEdgeId] | None = None,
) -> Portfolio:
    """Return a structurally equivalent portfolio without synthesizing edges.

    Automatic containment, summary-hub, and chronological edges are
    intentionally not generated. Edges should be added only for explicit
    ontology-supported assertions.

    ``edge_id_factory`` remains accepted for API compatibility, but is unused
    while the builder performs no inference.
    """
    del edge_id_factory
    return Portfolio(
        internal_portfolio_id=portfolio.internal_portfolio_id,
        records=portfolio.records,
        edges=portfolio.edges,
        executions=portfolio.executions,
    )
