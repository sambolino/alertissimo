"""Build canonical semantic portfolios from physical endpoint executions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from math import asin, cos, degrees, inf, isfinite, radians, sin, sqrt
import re
from collections.abc import Iterator, Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

import yaml

from alertissimo.data_layer.paths import PROVIDERS_ROOT
from alertissimo.data_layer.execution import EndpointRegistry, ExecutionResult
from alertissimo.data_layer.representations import (
    InternalPortfolioId,
    InternalRecordId,
    InternalRecordSource,
    Portfolio,
    SemanticRecord,
)
from alertissimo.data_layer.semantic_model.index import (
    SemanticModelIndex,
    load_semantic_model_index,
)
from alertissimo.data_layer.semantic_model.validation import (
    validate_portfolio_against_semantic_model,
)
from alertissimo.data_layer.transforms.antares import LOCUS_PAYLOADS, excluded_locus_fields, has_rubin_object_id, has_ztf_object_id

from .capability_graph import split_semantic_path
from .classification_headline import derive_output_taxa, load_policy
from .edge_builder import build_classification_measurement_edges
from .intrinsic_array_collector import (
    IntrinsicArrayCollectionError,
    collect_intrinsic_array_records,
)
from .mapping_schema import _load_yaml, validate_mapping_file
from .payload_paths import RawFieldMissing, extract_raw_field, payload_rows
from .terminal_values import prepare_terminal_values


class PortfolioBuildError(ValueError):
    """Raised when a portfolio cannot be built from registry resources."""


_MISSING = object()


@dataclass(frozen=True)
class _PreparedRawReference:
    """One payload-local raw reference prepared outside the per-item hot loop."""

    raw_field: str
    specification: Mapping[str, Any] | None
    object_key: str | None


@dataclass(frozen=True)
class _PreparedSemanticMapping:
    """One semantic field plus only the raw references relevant to one payload."""

    semantic_type: str
    relative_field: str
    references: tuple[_PreparedRawReference, ...]


def _prepare_mappings_by_payload(
    mappings: Mapping[str, Any],
    transforms: Mapping[str, Any],
) -> dict[str, tuple[_PreparedSemanticMapping, ...]]:
    """Index mapping work by payload before walking potentially large result sets.

    The YAML mapping order and per-field fallback/composition reference order remain
    unchanged.  This only moves invariant parsing and dictionary lookups out of the
    per-object normalization loop.
    """

    prepared: dict[str, list[_PreparedSemanticMapping]] = {}
    for semantic_path, raw_references in mappings.items():
        semantic_type, relative_field = split_semantic_path(semantic_path)
        specifications = transforms.get(semantic_path, {})
        references_by_payload: dict[str, list[_PreparedRawReference]] = {}
        for raw_reference in raw_references:
            payload_key, raw_field = raw_reference.split("#", 1)
            specification = specifications.get(raw_reference)
            object_key = specification.get("object_key") if specification else None
            references_by_payload.setdefault(payload_key, []).append(
                _PreparedRawReference(
                    raw_field=raw_field,
                    specification=specification,
                    object_key=object_key,
                )
            )
        for payload_key, references in references_by_payload.items():
            prepared.setdefault(payload_key, []).append(
                _PreparedSemanticMapping(
                    semantic_type=semantic_type,
                    relative_field=relative_field,
                    references=tuple(references),
                )
            )
    return {
        payload_key: tuple(payload_mappings)
        for payload_key, payload_mappings in prepared.items()
    }


SEMANTIC_TYPE_PLACEHOLDER_DEFAULTS = {
    "producer": "unknown",
}

SEMANTIC_TYPE_BINDING_FIELD_PATHS = {
    "producer": ("provenance.producer.id", "provenance.producer.name"),
}

# Only labels that explicitly become semantic identifiers are normalized.
# Ordinary dynamic-container binders retain their endpoint-specific value.
SEMANTIC_IDENTIFIER_PLACEHOLDERS = frozenset({"producer", "output"})


def _semantic_identifier(value: Any, *, preserve_case: bool = False) -> str:
    """Sanitize a path identifier; outputs retain case, producer slugs do not."""
    text = str(value).strip()
    if not preserve_case:
        text = text.lower()
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return normalized or "unknown"


_PLACEHOLDER_PATTERN = re.compile(r"\{([^{}]+)\}")


def _placeholder_name(segment: str) -> str | None:
    """Return the name of a placeholder that occupies an entire path segment."""
    if len(segment) >= 3 and segment.startswith("{") and segment.endswith("}"):
        name = segment[1:-1]
        if name and "{" not in name and "}" not in name:
            return name
    return None


def _collect_dynamic_field_bindings(
    fields: Mapping[str, Any],
) -> tuple[dict[str, Any], set[str]]:
    """Collect values supplied by final-segment placeholder fields."""
    bindings: dict[str, Any] = {}
    binder_paths: set[str] = set()
    for path, value in fields.items():
        placeholder = _placeholder_name(path.split(".")[-1])
        if placeholder is None:
            continue
        if placeholder in bindings and bindings[placeholder] != value:
            previous = bindings[placeholder]
            raise PortfolioBuildError(
                f"conflicting binding for placeholder {{{placeholder}}}: "
                f"{previous} vs {value}"
            )
        bindings[placeholder] = value
        binder_paths.add(path)
    return bindings, binder_paths


def _resolve_dynamic_field_paths(fields: dict[str, Any]) -> dict[str, Any]:
    """Bind final-segment placeholders and rewrite sibling relative paths."""
    bindings, binder_paths = _collect_dynamic_field_bindings(fields)

    resolved: dict[str, Any] = {}
    for path, value in fields.items():
        if path in binder_paths:
            continue
        segments = path.split(".")
        rewritten = []
        unresolved = False
        for segment in segments:
            name = _placeholder_name(segment)
            if name is not None and name not in bindings:
                unresolved = True
                break
            if name is None:
                rewritten.append(segment)
            elif name in SEMANTIC_IDENTIFIER_PLACEHOLDERS:
                rewritten.append(_semantic_identifier(bindings[name], preserve_case=name == "output"))
            else:
                rewritten.append(str(bindings[name]))
        if unresolved:
            continue
        resolved[".".join(rewritten)] = value
    return resolved


def _resolve_dynamic_semantic_type(
    semantic_type: str,
    fields: Mapping[str, Any],
) -> str:
    """Resolve semantic-type placeholders from binders, stable fields, or defaults."""
    bindings, _ = _collect_dynamic_field_bindings(fields)

    def replacement(match: re.Match[str]) -> str:
        placeholder = match.group(1)
        if placeholder in bindings:
            return str(bindings[placeholder])
        for field_path in SEMANTIC_TYPE_BINDING_FIELD_PATHS.get(placeholder, ()):
            if field_path in fields:
                return _semantic_identifier(fields[field_path])
        return SEMANTIC_TYPE_PLACEHOLDER_DEFAULTS.get(placeholder, match.group(0))

    return _PLACEHOLDER_PATTERN.sub(replacement, semantic_type)


def new_internal_portfolio_id() -> InternalPortfolioId:
    return InternalPortfolioId(f"portfolio:{uuid4().hex}")


def new_internal_record_id() -> InternalRecordId:
    return InternalRecordId(f"record:{uuid4().hex}")


def _is_empty_mapping_value(value: Any) -> bool:
    """Return whether a value is an explicitly empty scalar/container payload."""

    return isinstance(
        value,
        (str, bytes, bytearray, list, tuple, dict, set, frozenset),
    ) and len(value) == 0


def _is_null_mapping_value(value: Any) -> bool:
    # Packet databases can encode SQL nulls as nonfinite IEEE floats.
    return value is None or isinstance(value, float) and not isfinite(value)


def _should_skip_mapping_value(
    value: Any, specification: Mapping[str, Any] | None
) -> bool:
    if not specification:
        return False
    if specification.get("skip_null", False) and _is_null_mapping_value(value):
        return True
    if specification.get("skip_empty", False) and _is_empty_mapping_value(value):
        return True
    return False


def _row_field_is_missing(row: Any, field: str) -> bool:
    try:
        return _is_null_mapping_value(extract_raw_field(row, field))
    except RawFieldMissing:
        return True


def _decode_serialized_array(value: Any) -> list[Any]:
    """Decode JSON- or brace-delimited array text into a structured list.

    Some upstream stores serialize arrays using JSON brackets while others emit
    brace-delimited array text. Non-finite ``NaN``/``Infinity`` elements are
    unavailable numeric features and normalize to ``None`` so downstream JSON
    remains standards-compliant.
    """

    if isinstance(value, (list, tuple)):
        return list(value)
    if not isinstance(value, (str, bytes, bytearray)):
        raise TypeError(f"cannot decode serialized array from {value!r}")
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8")
    text = value.strip()
    if text.startswith("{") and text.endswith("}"):
        text = f"[{text[1:-1]}]"
    try:
        decoded = json.loads(text, parse_constant=lambda _: None)
    except json.JSONDecodeError as error:
        raise ValueError(f"cannot decode serialized array {value!r}") from error
    if not isinstance(decoded, list):
        raise ValueError(f"serialized array did not decode to a list: {value!r}")
    return decoded


def _uncertainty_is_unknown(row: Any, specification: Mapping[str, Any] | None) -> bool:
    """Suppress only source-flagged uncertainty; inspect this row without mutation."""
    guard = (specification or {}).get("uncertainty_guard")
    if guard is None:
        return False
    try:
        code = extract_raw_field(row, guard["field"])
    except RawFieldMissing:
        return True
    if code is None:
        return True
    if "index" in guard:
        if not isinstance(code, str) or guard["index"] >= len(code):
            return True
        code = code[guard["index"]]
    if "invalid_bits" in guard:
        return type(code) is not int or code < 0 or bool(code & guard["invalid_bits"])
    return code in guard["invalid_values"]


_TNS_DISPLAY_DATE = re.compile(
    r"(?P<day>[1-9]|[12][0-9]|3[01])(?P<ordinal>st|nd|rd|th) "
    r"(?P<month>[A-Z][a-z]+) (?P<year>[0-9]{4}) at "
    r"(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
)
_ENGLISH_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_MJD_EPOCH = datetime(1858, 11, 17, tzinfo=timezone.utc)


def _tns_discovery_datetime(value: Any, reference_mjd: Any) -> str | None:
    """Parse the TNS display date and verify its UTC epoch against the native MJD."""
    if not isinstance(value, str) or type(reference_mjd) not in (int, float):
        return None
    match = _TNS_DISPLAY_DATE.fullmatch(value)
    if match is None:
        return None
    day = int(match["day"])
    suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    if match["ordinal"] != suffix:
        return None
    try:
        timestamp = datetime(
            int(match["year"]), _ENGLISH_MONTHS.index(match["month"]) + 1, day,
            int(match["hour"]), int(match["minute"]), int(match["second"]), tzinfo=timezone.utc,
        )
        expected = _MJD_EPOCH + timedelta(days=reference_mjd)
    except (ValueError, OverflowError):
        return None
    if abs(timestamp - expected) > timedelta(seconds=1):
        return None
    return timestamp.isoformat()


def _apply_transform(
    value: Any, specification: Mapping[str, Any] | None, *, row: Any = None,
) -> Any:
    if not specification:
        return value
    if "bit_test" in specification:
        if type(value) is not int or value < 0:
            return None
        return bool(value & specification["bit_test"]["mask"])
    transform_type = specification.get("type")
    if transform_type is None:
        return value
    if transform_type == "boolean_not":
        return not bool(value)
    if transform_type == "string_character":
        index = specification["index"]
        if not isinstance(value, str) or index >= len(value):
            return None
        character = value[index]
        if "map" in specification:
            return specification["map"].get(character, specification.get("default", character))
        return character
    if transform_type == "value_map":
        fallback = specification.get("default", value)
        return specification["map"].get(value, fallback)
    if transform_type == "tns_discovery_datetime":
        mjd_field, = specification["requires"]
        try:
            reference_mjd = extract_raw_field(row, mjd_field)
        except RawFieldMissing:
            return None
        return _tns_discovery_datetime(value, reference_mjd)
    if transform_type == "jd_to_mjd":
        return value - 2400000.5
    if value is None:
        return None
    if transform_type == "array_decode":
        return _decode_serialized_array(value)
    if transform_type == "scale":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"cannot scale non-numeric value {value!r}")
        return value * specification["factor"]
    if transform_type == "to_string_strip":
        return str(value).strip()
    if transform_type == "catalogue_identifier":
        if isinstance(value, str):
            return value.strip() or None
        if type(value) is int:
            return str(value)
        if type(value) is float and value.is_integer() and abs(value) < 2**53:
            return str(int(value))
        return None
    if transform_type == "inverse_variance_to_error":
        if type(value) not in (int, float) or not 0 < value < inf:
            return None
        try:
            error = specification["factor"] / sqrt(value)
        except OverflowError:
            return None
        return error if isfinite(error) else None
    if transform_type == "positive_float":
        if isinstance(value, bool):
            return None
        try:
            numeric = float(value)
        except (OverflowError, TypeError, ValueError):
            return None
        return specification.get("default", numeric) if isfinite(numeric) and numeric > 0 else None
    if transform_type == "to_float":
        try:
            return float(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"cannot convert {value!r} to float") from error
    if transform_type == "to_int":
        if isinstance(value, int):
            return int(value)
        try:
            converted = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as error:
            raise ValueError(f"cannot convert {value!r} to int") from error
        if not converted.is_finite() or converted != converted.to_integral_value():
            raise ValueError(f"cannot convert non-integral value {value!r} to int")
        return int(converted)
    return value  # The mapping schema rejects unknown transform types.


_CROSSMATCH_GEOMETRY = {"position.ra", "position.dec", "separation.total"}


def _crossmatch_geometry_agrees(fields: Mapping[str, Any], params: Mapping[str, Any], tolerance: float) -> bool:
    centre_ra, centre_dec = params.get("ra"), params.get("dec")
    source_ra, source_dec = fields.get("position.ra"), fields.get("position.dec")
    separation = fields.get("separation.total")
    coordinates = (centre_ra, centre_dec, source_ra, source_dec, separation)
    if any(type(value) not in (int, float) for value in coordinates):
        return False
    if not (0 <= centre_ra <= 360 and 0 <= source_ra <= 360
            and -90 <= centre_dec <= 90 and -90 <= source_dec <= 90
            and 0 <= separation < inf):
        return False
    ra, dec, match_ra, match_dec = map(radians, coordinates[:4])
    haversine = sin((match_dec - dec) / 2)**2 + cos(dec) * cos(match_dec) * sin((match_ra - ra) / 2)**2
    measured = degrees(2 * asin(sqrt(min(1.0, haversine)))) * 3600
    return abs(measured - separation) <= tolerance


def _bound_target_ids(
    execution: ExecutionResult,
    *,
    providers_root: Path,
) -> tuple[Any, ...]:
    """Recover target identities declared by the physical request contract."""

    provenance = execution.execution_provenance
    try:
        spec = EndpointRegistry(providers_root).resolve(
            provenance.broker,
            provenance.origin,
            provenance.endpoint,
        )
    except (FileNotFoundError, KeyError):
        # Mapping-only fixtures and custom registries are valid normalization inputs.
        # Without an endpoint contract there is simply no request-binding evidence
        # from which to synthesize semantic object identity.
        return ()

    values: list[Any] = []
    for physical_name, declaration in spec.params.items():
        if not isinstance(declaration, Mapping) or declaration.get("bind") != "target_id":
            continue
        if physical_name not in provenance.params:
            continue
        raw_value = provenance.params[physical_name]
        collection = (declaration.get("binding") or {}).get("collection")
        if collection == "csv" and isinstance(raw_value, str):
            candidates = tuple(
                item.strip() for item in raw_value.split(",") if item.strip()
            )
        elif isinstance(raw_value, (list, tuple)):
            candidates = tuple(raw_value)
        else:
            candidates = (raw_value,)
        for candidate in candidates:
            if candidate is None or isinstance(candidate, bool):
                continue
            if candidate not in values:
                values.append(candidate)
    return tuple(values)


def _complete_minimal_summary_identity(
    records_by_object: dict[Any, list[SemanticRecord]],
    *,
    broker: str,
    origin: str,
    request_target_ids: tuple[Any, ...],
    make_record_id: Callable[[], InternalRecordId],
) -> None:
    """Expose object identity for target-bound retrievals without guessing.

    A target-bound execution supplies positive evidence that the normalized payload
    belongs to requested objects. Prefer an explicit per-object response partition
    identity when one exists, including for collection requests. If the response is
    undifferentiated, only a singleton target request can safely seed identity.
    Search-result partition keys are never promoted because those executions have no
    target-bound request evidence.
    """

    if not request_target_ids:
        return

    summary_type = f"summary@{origin}:{broker}"
    for partition_key, records in records_by_object.items():
        if any(
            record.semantic_type.split("@", 1)[0] == "summary"
            and record.get("identity.object_id") is not None
            for record in records
        ):
            continue

        object_id: Any = _MISSING
        if (
            isinstance(partition_key, tuple)
            and len(partition_key) == 2
            and partition_key[0] == "identity"
        ):
            object_id = partition_key[1]
        elif partition_key == ("single",) and len(request_target_ids) == 1:
            object_id = request_target_ids[0]

        if object_id is _MISSING:
            continue

        records.append(
            SemanticRecord(
                internal_record_id=make_record_id(),
                semantic_type=summary_type,
                fields={"identity.object_id": object_id},
                internal_source=None,
            )
        )


def _lasair_r0b_annotation(row: Any) -> tuple[dict[str, Any], object] | None:
    """Prepare the native r0b score and keep its blamed source out of record fields."""
    if not isinstance(row, Mapping) or row.get("topic") != "r0b_lvra":
        return None
    value = row.get("classification")
    if type(value) not in (int, float, str):
        return None
    try:
        score = float(value)
    except (ValueError, OverflowError):
        return None
    if not 0 <= score <= 1:
        return None

    version = row.get("version")
    fields = {"classification": score}
    if isinstance(version, str) and version.strip():
        fields["version"] = version
    metadata = row.get("classdict")
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except (ValueError, RecursionError):
            metadata = None
    blame = metadata.get("blame_diaSourceId") if isinstance(metadata, Mapping) else None
    return fields, blame


def _assemble_terminal_record(
    definition, items, execution, *, make_record_id, source, diagnostics,
):
    assembly = definition["assembly"]
    version = definition["row_filter"][assembly["version_field"]]
    candidate = execution.execution_provenance.params.get(assembly["request_identity"])
    if type(candidate) not in (int, str) or not str(candidate).strip():
        raise PortfolioBuildError(
            f"payload {source.payload_key!r} requires singular request identity {assembly['request_identity']!r}"
        )
    terminals = prepare_terminal_values(definition)
    fields = {}
    conflicts = set()
    for item in items:
        for terminal in terminals:
            path = terminal.bind(item.value)
            if path is None or path in conflicts:
                continue
            try:
                value = extract_raw_field(item.value, terminal.value_field)
            except RawFieldMissing:
                continue
            if type(value) not in (int, float) or _is_null_mapping_value(value):
                continue
            if path in fields and value != fields[path]:
                fields[path] = None
                conflicts.add(path)
            else:
                fields.setdefault(path, value)
    if conflicts and diagnostics is not None:
        # One bounded diagnostic per physical response, in stable path order.
        paths = ", ".join(repr(path[:160]) for path in sorted(conflicts)[:5])
        more = f" (+{len(conflicts) - 5} more)" if len(conflicts) > 5 else ""
        diagnostics.append(
            f"terminal_value_conflict: candidate {str(candidate)[:100]!r}, "
            f"version {version[:80]!r}: {paths}{more}"
        )
    if not items:
        return None
    fields.update({
        "identity.object_id": candidate,
        "provenance.channel.method": assembly["extractor"],
        "provenance.channel.science_version": version,
    })
    return SemanticRecord(
        internal_record_id=make_record_id(), semantic_type=assembly["record"],
        fields=fields, internal_source=source,
    )


def build_portfolios_from_execution(
    execution: ExecutionResult,
    *,
    mappings_path: Path | None = None,
    providers_root: Path | None = None,
    internal_portfolio_id: InternalPortfolioId | None = None,
    record_id_factory: Callable[[], InternalRecordId] | None = None,
    validate_semantic_model: bool = False,
    semantic_model: SemanticModelIndex | None = None,
    diagnostics: list[str] | None = None,
) -> tuple[Portfolio, ...]:
    """Normalize one physical execution into execution-local object Portfolios."""
    root = Path(providers_root) if providers_root is not None else PROVIDERS_ROOT
    mappings_from_registry = mappings_path is None
    if mappings_from_registry:
        provenance = execution.execution_provenance
        mappings_path = root / provenance.broker / provenance.origin / "mappings.yaml"
        if not mappings_path.is_file():
            raise PortfolioBuildError(
                f"cannot resolve mappings.yaml for {provenance.broker}/"
                f"{provenance.origin} under {root}"
            )
    else:
        mappings_path = Path(mappings_path)

    try:
        validate_mapping_file(mappings_path)
        document = _load_yaml(mappings_path)
    except (OSError, yaml.YAMLError) as error:
        raise PortfolioBuildError(
            f"cannot load portfolio mappings from {mappings_path}: {error}"
        ) from error

    payload_definitions = document["payloads"]
    mappings = document["mappings"]
    transforms = document.get("transforms", {})
    mappings_by_payload = _prepare_mappings_by_payload(mappings, transforms)
    records_by_object: dict[Any, list[SemanticRecord]] = {}
    blamed_dia_sources: dict[InternalRecordId, object] = {}
    make_record_id = record_id_factory or new_internal_record_id
    broker, origin = execution.execution_provenance.broker, execution.execution_provenance.origin
    inventory_path = root / broker / origin / "classifiers.yaml"
    classifier_methods = None

    # Search endpoints may return one-shot iterators. Materialize once so all
    # payload definitions in this build see the identical finite result set.
    payload = execution.payload
    if isinstance(payload, Iterator):
        payload = tuple(payload)

    for payload_key, payload_definition in payload_definitions.items():
        endpoint = payload_definition.get("endpoint", payload_key)
        if endpoint != execution.execution_provenance.endpoint:
            continue
        payload_path = payload_definition["path"]
        partition = payload_definition.get("object_partition")
        # Unmapped payload definitions are deliberately harmless.
        if partition is None:
            continue
        # A mapped non-object payload remains part of semantic registry
        # validation, but cannot create an astronomical-object Portfolio.
        if partition["mode"] == "none":
            continue
        payload_mappings = mappings_by_payload.get(payload_key, ())
        params = execution.execution_provenance.params
        tolerance = payload_definition.get("crossmatch_distance_tolerance_arcsec")
        guarded_types = set()
        if tolerance is not None:
            geometry_by_type = {}
            for mapping in payload_mappings:
                if mapping.semantic_type.startswith("crossmatch@") and mapping.relative_field in _CROSSMATCH_GEOMETRY:
                    geometry_by_type.setdefault(mapping.semantic_type, set()).add(mapping.relative_field)
            guarded_types = {record for record, fields in geometry_by_type.items() if fields == _CROSSMATCH_GEOMETRY}
        items = payload_rows(payload, key=payload_key, definition=payload_definition)
        if "assembly" in payload_definition:
            assembled = _assemble_terminal_record(
                payload_definition, items, execution, make_record_id=make_record_id,
                source=InternalRecordSource(
                    internal_execution_id=execution.internal_execution_id,
                    payload_key=payload_key, payload_path=payload_path,
                ), diagnostics=diagnostics,
            )
            if assembled is not None:
                records_by_object.setdefault(("single",), []).append(assembled)
            continue
        antares_locus = broker == "antares" and payload_key in LOCUS_PAYLOADS
        rubin_cone = antares_locus and origin == "lsst" and payload_key == "cone_loci"
        native_search = antares_locus and payload_key == "search_loci" and "native_text" in params
        check_identity = (has_rubin_object_id if origin == "lsst" else has_ztf_object_id)
        missing_survey_id = 0
        for item in items:
            row = item.value
            if (rubin_cone or native_search) and not check_identity(row):
                missing_survey_id += 1
                continue
            excluded_raw_fields = excluded_locus_fields(row, origin) if antares_locus else ()
            blame = None
            if broker == "lasair" and origin == "lsst" and payload_key == "annotations":
                annotation = _lasair_r0b_annotation(row)
                if annotation is None:
                    continue
                row, blame = annotation
            mode = partition["mode"]
            if mode == "single":
                partition_key: Any = ("single",)
            else:
                source = item.value if mode == "field" else item.root_value
                try:
                    partition_value = extract_raw_field(source, partition["field"])
                except RawFieldMissing as error:
                    raise PortfolioBuildError(
                        f"payload {payload_key!r} object partition field "
                        f"{partition['field']!r} is missing"
                    ) from error
                if partition_value is None or isinstance(partition_value, bool):
                    raise PortfolioBuildError(
                        f"payload {payload_key!r} has unusable object partition "
                        f"value {partition_value!r}"
                    )
                try:
                    hash(partition_value)
                except TypeError as error:
                    raise PortfolioBuildError(
                        f"payload {payload_key!r} has unhashable object partition value"
                    ) from error
                # Field and root-field declarations intentionally share identity.
                partition_key = ("identity", partition_value)
            fields_by_type: dict[str, dict[str, Any]] = {}
            for prepared_mapping in payload_mappings:
                semantic_type = prepared_mapping.semantic_type
                relative_field = prepared_mapping.relative_field
                ordinary_value: Any = _MISSING
                composed_entries: dict[str, Any] = {}
                for prepared_reference in prepared_mapping.references:
                    raw_field = prepared_reference.raw_field
                    if raw_field in excluded_raw_fields:
                        continue
                    specification = prepared_reference.specification
                    object_key = prepared_reference.object_key
                    # Once an ordinary fallback succeeds, only composition
                    # references still need evaluation for conflict detection.
                    if object_key is None and ordinary_value is not _MISSING:
                        continue
                    try:
                        # Guards inspect only this payload row, before value transforms.
                        # False, zero and empty values are present; null and nonfinite values are absent.
                        options = specification or {}
                        if (any(_row_field_is_missing(row, field) for field in options.get("requires", ()))
                            or any(not _row_field_is_missing(row, field) for field in options.get("requires_missing", ()))):
                            continue
                        guard = options.get("requires_match")
                        if guard is not None:
                            evidence = extract_raw_field(row, guard["field"])
                            if not isinstance(evidence, str) or re.fullmatch(guard["pattern"], evidence) is None:
                                continue
                        if _uncertainty_is_unknown(row, specification):
                            continue
                        value = extract_raw_field(row, raw_field)
                    except RawFieldMissing:
                        continue
                    # Skip explicit null/empty sentinels both before and after
                    # transforms. The second check handles transforms that turn
                    # a serialized value into an empty structured value.
                    if _should_skip_mapping_value(value, specification):
                        continue
                    value = _apply_transform(value, specification, row=row)
                    if _should_skip_mapping_value(value, specification):
                        continue
                    if object_key is not None:
                        if object_key in composed_entries and composed_entries[object_key] != value:
                            raise PortfolioBuildError(
                                f"conflicting values for object key {object_key!r} in "
                                f"{semantic_type}.{relative_field}: "
                                f"{composed_entries[object_key]!r} vs {value!r}"
                            )
                        composed_entries[object_key] = value
                        continue
                    ordinary_value = value

                if ordinary_value is not _MISSING and composed_entries:
                    raise PortfolioBuildError(
                        f"mixed ordinary assignment and object composition for "
                        f"{semantic_type}.{relative_field}"
                    )
                if composed_entries:
                    fields_by_type.setdefault(semantic_type, {})[relative_field] = composed_entries
                elif ordinary_value is not _MISSING:
                    fields_by_type.setdefault(semantic_type, {})[relative_field] = ordinary_value

            for semantic_type, fields in fields_by_type.items():
                if not fields:
                    continue
                if semantic_type in guarded_types and not _crossmatch_geometry_agrees(fields, params, tolerance):
                    continue
                semantic_type = _resolve_dynamic_semantic_type(semantic_type, fields)
                fields = _resolve_dynamic_field_paths(fields)
                if antares_locus and semantic_type.startswith("summary@") and any(
                    path.startswith("photometry.") and ".feature." in path for path in fields
                ):
                    fields["provenance.feature_extractor"] = "lc_feature_extractor"
                if not fields:
                    continue
                noun, _, qualifiers = semantic_type.partition("@")
                producer, _, channel = qualifiers.partition(":")
                if broker == "alerce" and payload_key == "catshtm_crossmatch" and noun == "crossmatch":
                    radius = params.get("radius")
                    if "separation.total" in fields and type(radius) in (int, float) and 0 < radius < inf:
                        fields["search_radius"] = radius
                    for path, probability in tuple(fields.items()):
                        if path.startswith("classification.assessment.") and path.endswith(".probability"):
                            if type(probability) not in (int, float) or not 0 <= probability <= 1:
                                del fields[path]
                    if not fields:
                        continue
                prefix = {"classification": "", "crossmatch": "classification."}.get(noun)
                if prefix is not None and producer and channel in ("", broker):
                    scopes = []
                    if any(path.startswith((prefix + "assessment.", prefix + "contest.")) for path in fields):
                        scopes.append((prefix, producer))
                    if noun == "crossmatch" and broker == "lasair" and "transient.classification.best.class" in fields:
                        scopes.append(("transient.classification.", "sherlock"))
                    for output_prefix, vocabulary_owner in scopes:
                        if classifier_methods is None:
                            classifier_methods = ({method["producer"]: method for method in
                                                   load_policy(broker, origin, providers_root=root)["classifiers"]}
                                                  if inventory_path.is_file() else {})
                        fields.update(derive_output_taxa(fields, prefix=output_prefix, origin=origin,
                                                         method=classifier_methods.get(vocabulary_owner)))
                record_id = make_record_id()
                if semantic_type == "classification@r0b_lvra:lasair" and blame is not None:
                    blamed_dia_sources[record_id] = blame
                records_by_object.setdefault(partition_key, []).append(
                    SemanticRecord(
                        internal_record_id=record_id,
                        semantic_type=semantic_type,
                        fields=fields,
                        internal_source=InternalRecordSource(
                            internal_execution_id=execution.internal_execution_id,
                            payload_key=payload_key,
                            payload_path=payload_path,
                            payload_index=item.payload_index,
                        ),
                    )
                )

        if missing_survey_id and diagnostics is not None:
            survey = "Rubin" if origin == "lsst" else "ZTF"
            diagnostics.append(
                f"candidate_survey_identity_missing: {broker}/{origin}/{endpoint} "
                f"excluded {missing_survey_id} loci without a {survey} object ID"
            )

    try:
        records_by_object = {
            partition_key: list(collect_intrinsic_array_records(records))
            for partition_key, records in records_by_object.items()
        }
    except IntrinsicArrayCollectionError as error:
        raise PortfolioBuildError(
            f"cannot collect intrinsic semantic arrays: {error}"
        ) from error

    request_target_ids = (
        _bound_target_ids(execution, providers_root=root)
        if mappings_from_registry
        else ()
    )
    _complete_minimal_summary_identity(
        records_by_object,
        broker=document.get("broker", execution.execution_provenance.broker),
        origin=document.get("origin", execution.execution_provenance.origin),
        request_target_ids=request_target_ids,
        make_record_id=make_record_id,
    )

    if internal_portfolio_id is not None and len(records_by_object) != 1:
        raise PortfolioBuildError(
            "internal_portfolio_id requires exactly one normalized object; "
            f"found {len(records_by_object)}"
        )
    portfolios = tuple(
        Portfolio(
            internal_portfolio_id=internal_portfolio_id or new_internal_portfolio_id(),
            records=tuple(records),
            edges=build_classification_measurement_edges(
                records, broker=broker, origin=origin, blamed_dia_sources=blamed_dia_sources,
            ),
            executions=(execution.execution_provenance,),
        )
        for records in records_by_object.values()
    )
    if validate_semantic_model:
        effective_semantic_model = semantic_model or load_semantic_model_index()
        for portfolio in portfolios:
            validate_portfolio_against_semantic_model(
                portfolio,
                effective_semantic_model,
            )
    return portfolios


def build_portfolio_from_execution(
    execution: ExecutionResult,
    *,
    mappings_path: Path | None = None,
    providers_root: Path | None = None,
    internal_portfolio_id: InternalPortfolioId | None = None,
    record_id_factory: Callable[[], InternalRecordId] | None = None,
    validate_semantic_model: bool = False,
    semantic_model: SemanticModelIndex | None = None,
) -> Portfolio:
    """Strict compatibility API for endpoints known to return one object."""
    portfolios = build_portfolios_from_execution(
        execution,
        mappings_path=mappings_path,
        providers_root=providers_root,
        internal_portfolio_id=internal_portfolio_id,
        record_id_factory=record_id_factory,
        validate_semantic_model=validate_semantic_model,
        semantic_model=semantic_model,
    )
    if len(portfolios) != 1:
        raise PortfolioBuildError(
            "singular portfolio builder requires exactly one normalized object; "
            f"found {len(portfolios)}"
        )
    return portfolios[0]
