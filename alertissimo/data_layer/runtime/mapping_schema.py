"""Validation for the human-authored minimal provider mapping schema."""

from __future__ import annotations

import argparse
from copy import deepcopy
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import re
from typing import Any

import yaml

from alertissimo.data_layer.semantic_model import SemanticPathModel
from alertissimo.data_layer.semantic_model import semantic_paths

from . import safe_load_yaml
from .terminal_values import prepare_terminal_values, terminal_inputs


class MappingSchemaError(ValueError):
    """Raised when a registry YAML file does not satisfy the minimal schema."""


class InvalidSemanticPathError(MappingSchemaError):
    """Raised with all mapping keys that cannot be composed from the ontology."""


MAPPING_KEYS = {
    "broker", "origin", "payloads", "mappings", "transforms", "description", "notes",
}
PAYLOAD_KEYS = {"path", "endpoint", "description", "row_filter", "object_partition", "assembly", "terminal_values",
                "crossmatch_distance_tolerance_arcsec"}
OBJECT_PARTITION_KEYS = {"mode", "field"}
TRANSFORM_KEYS = {
    "type", "map", "default", "factor", "skip_null", "skip_empty", "note", "object_key",
    "requires", "requires_missing", "requires_match", "index", "uncertainty_guard", "bit_test", "count_scope",
}
TRANSFORM_TYPES = {
    "boolean_not",
    "value_map",
    "jd_to_mjd",
    "array_decode",
    "to_string_strip",
    "catalogue_identifier",
    "to_float",
    "positive_float",
    "to_int",
    "scale",
    "inverse_variance_to_error",
    "tns_discovery_datetime",
    "string_character",
}
UNMAPPED_KEYS = {"broker", "origin", "unmapped", "notes"}
UNMAPPED_VALUE_KEYS = {"reason", "note", "candidate_meaning"}
OLD_HELPER_KEYS = {
    "sources", "attribute_inventory", "mapping_policy", "availability",
    "source_fields", "field_status", "record_type", "object_summary", "endpoints",
}
BINDING_KEYS = {
    "collection",
    "max_items",
    "roles",
    "adapter",
    "adapter_options",
    "time_context",
}


@lru_cache(maxsize=64)
def _parsed_yaml(path: Path, digest: bytes, content: bytes) -> Any:
    """Parse the hashed bytes, not a second read that could describe another revision."""
    return safe_load_yaml(content, source=path)


def _load_yaml(path: Path) -> Any:
    try:
        path = path.resolve()
        content = path.read_bytes()
        return deepcopy(_parsed_yaml(path, hashlib.sha256(content).digest(), content))
    except (OSError, yaml.YAMLError) as exc:
        raise MappingSchemaError(f"{path}: cannot read YAML: {exc}") from exc


def _mapping(value: Any, where: str) -> dict[Any, Any]:
    if not isinstance(value, dict):
        raise MappingSchemaError(f"{where} must be a mapping")
    return value


def _nonempty_string(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MappingSchemaError(f"{where} must be a non-empty string")
    return value


def _allowed_keys(value: dict[Any, Any], allowed: set[str], where: str) -> None:
    unsupported = set(value) - allowed
    if unsupported:
        raise MappingSchemaError(f"{where} has unsupported key(s): {', '.join(map(str, sorted(unsupported, key=str)))}")


def _validate_payload_key(key: Any, where: str) -> str:
    key = _nonempty_string(key, where)
    if "#" in key or key.startswith(".") or key.endswith(".") or any(c.isspace() for c in key):
        raise MappingSchemaError(f"{where} is not a valid payload key: {key!r}")
    return key


def _validate_payload_path(value: Any, where: str) -> str:
    """Validate the deliberately small payload-root/path notation."""
    value = _nonempty_string(value, where)
    if value in (".", "[]"):
        return value
    path = value[3:] if value.startswith("[].") else value
    suffix = path[-2:] if path.endswith(("[]", "{}")) else ""
    collection_path = path[:-2] if suffix else path
    if (
        not suffix
        or not collection_path
        or "[]" in collection_path
        or "{}" in collection_path
        or any(
            not part or not part.replace("_", "a").isalnum()
            for part in collection_path.split(".")
        )
    ):
        raise MappingSchemaError(
            f"{where} must be '.' or a collection path ending in '[]' or '{{}}'"
        )
    return value


def _validate_raw_reference(reference: Any, payloads: set[str], where: str) -> None:
    if not isinstance(reference, str) or reference.count("#") != 1:
        raise MappingSchemaError(f"{where} must be a string containing exactly one '#'")
    payload_key, raw_field = reference.split("#")
    if not payload_key or not raw_field:
        raise MappingSchemaError(f"{where} must have non-empty payload and raw field parts")
    if payload_key != payload_key.strip() or raw_field != raw_field.strip():
        raise MappingSchemaError(f"{where} must not contain whitespace around either part")
    if payload_key not in payloads:
        raise MappingSchemaError(f"{where} references unknown payload {payload_key!r}")


def _validate_binding(binding: dict[Any, Any], param: dict[Any, Any], where: str) -> None:
    """Validate collection and native/composite request-binding metadata."""

    _allowed_keys(binding, BINDING_KEYS, where)
    if "time_context" in binding:
        # Share the compiler's strict alternate-encoder contract. Allowing the
        # key alone would hide malformed operands/options until execution.
        from ..transforms.request import time_binding_bounds, time_context_declaration

        try:
            time_binding_bounds(time_context_declaration(param))
        except (TypeError, ValueError) as error:
            raise MappingSchemaError(f"{where}: invalid time_context binding: {error}") from error
    collection = binding.get("collection")
    max_items = binding.get("max_items")
    roles = binding.get("roles")
    adapter = binding.get("adapter")
    adapter_options = binding.get("adapter_options")
    direct_role = param.get("bind")

    if roles is not None:
        if (
            not isinstance(roles, list)
            or not roles
            or any(not isinstance(role, str) or not role.strip() for role in roles)
            or len(set(roles)) != len(roles)
        ):
            raise MappingSchemaError(
                f"{where}: roles must be a non-empty list of unique non-empty strings"
            )
        if direct_role is not None:
            raise MappingSchemaError(
                f"{where}: bind and binding.roles are mutually exclusive"
            )

    if adapter is not None:
        adapter = _nonempty_string(adapter, f"{where}: adapter")
        module, separator, attribute = adapter.partition(":")
        if not separator or not module or not attribute:
            raise MappingSchemaError(
                f"{where}: adapter must use 'package.module:callable' syntax"
            )
        if direct_role is None and roles is None:
            raise MappingSchemaError(
                f"{where}: adapter requires bind or binding.roles"
            )

    if adapter_options is not None:
        if adapter is None:
            raise MappingSchemaError(
                f"{where}: adapter_options requires an adapter"
            )
        if not isinstance(adapter_options, dict):
            raise MappingSchemaError(
                f"{where}: adapter_options must be a mapping"
            )
        if any(not isinstance(key, str) or not key for key in adapter_options):
            raise MappingSchemaError(
                f"{where}: adapter_options keys must be non-empty strings"
            )

    if roles is not None and adapter is None:
        raise MappingSchemaError(
            f"{where}: binding.roles requires an adapter"
        )

    if collection is not None:
        if direct_role is None:
            raise MappingSchemaError(
                f"{where}: collection metadata requires an explicit canonical bind"
            )
        if roles is not None:
            raise MappingSchemaError(
                f"{where}: collection binding cannot compose binding.roles"
            )
        if collection not in {"csv", "adapter"}:
            raise MappingSchemaError(f"{where}: unknown collection transform {collection!r}")
        if collection == "csv" and adapter is not None:
            raise MappingSchemaError(
                f"{where}: csv collection cannot declare an adapter"
            )
        if collection == "adapter" and adapter is None:
            raise MappingSchemaError(
                f"{where}: adapter collection requires an adapter"
            )
    elif max_items is not None:
        raise MappingSchemaError(f"{where}: max_items requires a collection binding")

    if max_items is not None and (
        isinstance(max_items, bool) or not isinstance(max_items, int) or max_items <= 0
    ):
        raise MappingSchemaError(f"{where}: max_items must be a positive integer")

    if collection is None and roles is None and adapter is None:
        raise MappingSchemaError(
            f"{where}: binding metadata must declare collection, roles, or adapter"
        )


def _validate_endpoints(path: Path, endpoints_used: list[tuple[str, str]]) -> None:
    if not path.exists():
        return
    document = _mapping(_load_yaml(path), str(path))
    endpoints = _mapping(document.get("endpoints"), f"{path}: endpoints")
    for endpoint_name, raw_endpoint in endpoints.items():
        endpoint = _mapping(raw_endpoint, f"{path}: endpoint {endpoint_name!r}")
        params = _mapping(endpoint.get("params", {}), f"{path}: endpoint {endpoint_name!r} params")
        for param_name, raw_param in params.items():
            param = _mapping(raw_param or {}, f"{path}: endpoint {endpoint_name!r} param {param_name!r}")
            binding = param.get("binding")
            if binding is None:
                continue
            where = f"{path}: endpoint {endpoint_name!r} param {param_name!r} binding"
            _validate_binding(_mapping(binding, where), param, where)
    for payload_key, endpoint in endpoints_used:
        if endpoint not in endpoints:
            raise MappingSchemaError(
                f"payload {payload_key!r} uses unknown endpoint {endpoint!r} from {path.name}"
            )


def _validate_unmapped(path: Path, broker: str, origin: str, payloads: set[str]) -> set[str]:
    if not path.exists():
        return set()
    document = _mapping(_load_yaml(path), str(path))
    _allowed_keys(document, UNMAPPED_KEYS, str(path))
    for required in ("broker", "origin", "unmapped"):
        if required not in document:
            raise MappingSchemaError(f"{path}: missing required key {required!r}")
    if document["broker"] != broker:
        raise MappingSchemaError(f"{path}: broker does not match mappings.yaml")
    if document["origin"] != origin:
        raise MappingSchemaError(f"{path}: origin does not match mappings.yaml")
    if "notes" in document and not isinstance(document["notes"], str):
        raise MappingSchemaError(f"{path}: notes must be a string")
    entries = document["unmapped"]
    if not isinstance(entries, list):
        raise MappingSchemaError(f"{path}: unmapped must be a list")
    references: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"{path}: unmapped[{index}]"
        if not isinstance(entry, dict) or len(entry) != 1:
            raise MappingSchemaError(f"{where} must be a one-entry mapping")
        reference, details = next(iter(entry.items()))
        _validate_raw_reference(reference, payloads, where)
        if reference in references:
            raise MappingSchemaError(f"{where} duplicates unmapped reference {reference!r}")
        references.add(reference)
        details = _mapping(details, f"{where} value")
        _allowed_keys(details, UNMAPPED_VALUE_KEYS, f"{where} value")
        if "reason" not in details:
            raise MappingSchemaError(f"{where} is missing required key 'reason'")
        _nonempty_string(details["reason"], f"{where} reason")
        for optional in ("note", "candidate_meaning"):
            if optional in details and not isinstance(details[optional], str):
                raise MappingSchemaError(f"{where} {optional} must be a string")
    return references


def _validate_row_filter(value: Any, where: str) -> None:
    for field, expected in _mapping(value, where).items():
        _nonempty_string(field, f"{where} key")
        if type(expected) not in (type(None), str, int, float, bool):
            raise MappingSchemaError(f"{where} values must be scalar")
        if type(expected) is float and not math.isfinite(expected):
            raise MappingSchemaError(f"{where} values must be finite")


def validate_terminal_payload(definition, semantic_model, where, endpoint=None):
    """Validate optional row filtering, crossmatch geometry and assembly."""
    _validate_row_filter(definition.get("row_filter", {}), f"{where} row_filter")
    if "crossmatch_distance_tolerance_arcsec" in definition:
        tolerance = definition["crossmatch_distance_tolerance_arcsec"]
        if type(tolerance) not in (int, float) or not 0 < tolerance < math.inf:
            raise MappingSchemaError(f"{where} crossmatch_distance_tolerance_arcsec must be positive and finite")
    assembly_keys = {"record", "request_identity", "version_field", "extractor"}
    if not {"assembly", "terminal_values"} & definition.keys():
        return
    assembly = _mapping(definition.get("assembly"), f"{where} assembly")
    _allowed_keys(assembly, assembly_keys, f"{where} assembly")
    for key in sorted(assembly_keys):
        _nonempty_string(assembly.get(key), f"{where} assembly {key}")
    if definition.get("object_partition") != {"mode": "single"}:
        raise MappingSchemaError(f"{where} assembly requires a single object partition")
    record = assembly["record"]
    if "." in record or not all(semantic_model.is_valid(f"{record}.{path}") for path in (
        "identity.object_id", "provenance.channel.method", "provenance.channel.science_version",
    )):
        raise MappingSchemaError(f"{where} invalid assembly record {record!r}")
    version = definition.get("row_filter", {}).get(assembly["version_field"])
    _nonempty_string(version, f"{where} assembly requires an exact version row_filter")
    if endpoint is not None:
        parameters = _mapping(endpoint.get("params", {}), f"{where} endpoint params")
        parameter = _mapping(parameters.get(assembly["request_identity"], {}), f"{where} request_identity parameter")
        binding = _mapping(parameter.get("binding") or {}, f"{where} request_identity binding")
        if (parameter.get("bind") != "target_id" or binding.get("collection")
                or parameter.get("required") is not True):
            raise MappingSchemaError(f"{where} assembly request_identity must be a required singular target_id")

    items = definition.get("terminal_values")
    if not isinstance(items, list) or not items:
        raise MappingSchemaError(f"{where} terminal_values must be a non-empty list")
    paths = set()
    for item in items:
        item = _mapping(item, f"{where} terminal value")
        _allowed_keys(item, {"path", "value", "bindings", "row_filter"}, f"{where} terminal value")
        path = _nonempty_string(item.get("path"), f"{where} terminal path")
        _nonempty_string(item.get("value"), f"{where} terminal value field")
        if not re.fullmatch(r"(?:[A-Za-z0-9_+-]+|\{[A-Za-z0-9_-]+\})(?:\.(?:[A-Za-z0-9_+-]+|\{[A-Za-z0-9_-]+\}))*", path):
            raise MappingSchemaError(f"{where} invalid terminal path {path!r}")
        if path in paths or path in {"identity.object_id", "provenance.channel.method", "provenance.channel.science_version"}:
            raise MappingSchemaError(f"{where} conflicting terminal path {path!r}")
        paths.add(path)
        bindings = _mapping(item.get("bindings"), f"{where} terminal bindings")
        if set(re.findall(r"\{([^{}]+)\}", path)) != set(bindings):
            raise MappingSchemaError(f"{where} terminal path placeholders require exactly matching bindings")
        for binding in bindings.values():
            binding = _mapping(binding, f"{where} terminal binding")
            _allowed_keys(binding, {"field", "map", "identifier"}, f"{where} terminal binding")
            _nonempty_string(binding.get("field"), f"{where} terminal binding field")
            if ("map" in binding) == ("identifier" in binding):
                raise MappingSchemaError(f"{where} terminal binding requires one of map or identifier")
            if "map" in binding:
                values = _mapping(binding["map"], f"{where} terminal binder map")
                if not values or any(
                    type(key) not in (int, str) or not isinstance(value, str)
                    or not re.fullmatch(r"[A-Za-z0-9_+-]+", value)
                    for key, value in values.items()
                ):
                    raise MappingSchemaError(f"{where} invalid terminal binder map")
            elif binding["identifier"] != "preserve_case":
                raise MappingSchemaError(f"{where} terminal identifier must use preserve_case")
        _validate_row_filter(item.get("row_filter", {}), f"{where} terminal row_filter")

    concrete = set()
    for item in prepare_terminal_values(definition):
        for path in item.paths():
            if path in concrete:
                raise MappingSchemaError(f"{where} conflicting terminal path {path!r}")
            if not semantic_model.is_scalar_path(f"{record}.{path}"):
                raise InvalidSemanticPathError(f"{where} ontology-invalid terminal path {record}.{path}")
            concrete.add(path)


def validate_mapping_file(path: str | Path) -> None:
    """Validate one mappings.yaml and its sibling registry files, if present."""
    path = Path(path).resolve()
    dependencies = (path, path.with_name("endpoints.yaml"), path.with_name("unmapped_fields.yaml"),
                    Path(semantic_paths.ONTOLOGY_PATH).resolve())
    try:
        revision = tuple((source, hashlib.sha256(source.read_bytes()).digest() if source.exists() else None)
                         for source in dependencies)
    except OSError as exc:
        raise MappingSchemaError(f"{path}: cannot read YAML dependencies: {exc}") from exc
    _validate_mapping_file(path, revision)


@lru_cache(maxsize=64)
def _validate_mapping_file(path: Path, revision: tuple) -> None:
    """Cache successful validation only, including optional siblings and ontology."""
    document = _mapping(_load_yaml(path), str(path))
    _allowed_keys(document, MAPPING_KEYS, str(path))
    for required in ("broker", "origin", "payloads", "mappings"):
        if required not in document:
            raise MappingSchemaError(f"{path}: missing required key {required!r}")
    broker = _nonempty_string(document["broker"], f"{path}: broker")
    origin = _nonempty_string(document["origin"], f"{path}: origin")
    for optional in ("description", "notes"):
        if optional in document and not isinstance(document[optional], str):
            raise MappingSchemaError(f"{path}: {optional} must be a string")

    payload_definitions = _mapping(document["payloads"], f"{path}: payloads")
    if not payload_definitions:
        raise MappingSchemaError(f"{path}: payloads must not be empty")
    semantic_model = SemanticPathModel.from_ontology()
    endpoint_file = path.with_name("endpoints.yaml")
    endpoint_defs = {}
    if endpoint_file.is_file() and any(isinstance(definition, dict) and "assembly" in definition
                                       for definition in payload_definitions.values()):
        endpoint_doc = _mapping(_load_yaml(endpoint_file), str(endpoint_file))
        endpoint_defs = _mapping(endpoint_doc.get("endpoints"), f"{endpoint_file}: endpoints")
    endpoints_used: list[tuple[str, str]] = []
    payloads: set[str] = set()
    for raw_key, raw_definition in payload_definitions.items():
        key = _validate_payload_key(raw_key, f"{path}: payload key")
        payloads.add(key)
        definition = _mapping(raw_definition, f"{path}: payload {key!r}")
        _allowed_keys(definition, PAYLOAD_KEYS, f"{path}: payload {key!r}")
        if "path" not in definition:
            raise MappingSchemaError(f"{path}: payload {key!r} is missing required key 'path'")
        _validate_payload_path(definition["path"], f"{path}: payload {key!r} path")
        if "object_partition" in definition:
            partition = _mapping(definition["object_partition"], f"{path}: payload {key!r} object_partition")
            _allowed_keys(partition, OBJECT_PARTITION_KEYS, f"{path}: payload {key!r} object_partition")
            mode = partition.get("mode")
            if mode not in {"none", "single", "field", "root_field"}:
                raise MappingSchemaError(f"{path}: payload {key!r} object_partition mode must be one of ['field', 'none', 'root_field', 'single']")
            if mode in {"none", "single"} and "field" in partition:
                raise MappingSchemaError(f"{path}: payload {key!r} {mode} object_partition must not define field")
            if mode in {"field", "root_field"}:
                if "field" not in partition:
                    raise MappingSchemaError(f"{path}: payload {key!r} {mode} object_partition requires field")
                _nonempty_string(partition["field"], f"{path}: payload {key!r} object_partition field")
        endpoint = definition.get("endpoint", key)
        _nonempty_string(endpoint, f"{path}: payload {key!r} endpoint")
        if "description" in definition and not isinstance(definition["description"], str):
            raise MappingSchemaError(f"{path}: payload {key!r} description must be a string")
        validate_terminal_payload(definition, semantic_model, f"{path}: payload {key!r}",
                                  endpoint_defs.get(endpoint))
        endpoints_used.append((key, endpoint))

    mappings = _mapping(document["mappings"], f"{path}: mappings")
    mapped_references = {f"{key}#{field}" for key, definition in payload_definitions.items()
                         for field in terminal_inputs(definition)}
    invalid_semantic_paths: list[str] = []
    for semantic_path, references in mappings.items():
        semantic_path = _nonempty_string(semantic_path, f"{path}: semantic path")
        if ("@" not in semantic_path or any(c.isspace() for c in semantic_path)
                or semantic_path in OLD_HELPER_KEYS):
            raise MappingSchemaError(f"{path}: invalid semantic path {semantic_path!r}")
        if not semantic_model.is_valid(semantic_path):
            invalid_semantic_paths.append(semantic_path)
        if not isinstance(references, list) or not references:
            raise MappingSchemaError(f"{path}: mapping {semantic_path!r} must be a non-empty list")
        for index, reference in enumerate(references):
            _validate_raw_reference(reference, payloads, f"{path}: {semantic_path}[{index}]")
            payload_key = reference.split("#", 1)[0]
            if "assembly" in payload_definitions[payload_key]:
                raise MappingSchemaError(f"{path}: an assembled payload cannot also use ordinary mappings")
            mapped_references.add(reference)

    if invalid_semantic_paths:
        formatted = ", ".join(repr(value) for value in invalid_semantic_paths)
        raise InvalidSemanticPathError(
            f"{path}: ontology-invalid semantic path(s): {formatted}"
        )

    mapped_payloads = {reference.split("#", 1)[0] for reference in mapped_references}
    for payload_key in mapped_payloads:
        if "object_partition" not in payload_definitions[payload_key]:
            raise MappingSchemaError(
                f"{path}: mapped payload {payload_key!r} is missing required key 'object_partition'"
            )

    transforms = document.get("transforms", {})
    transforms = _mapping(transforms, f"{path}: transforms")
    required_row_fields: list[tuple[str, str]] = []
    for semantic_path, raw_transforms in transforms.items():
        if semantic_path not in mappings:
            raise MappingSchemaError(
                f"{path}: transform semantic path {semantic_path!r} is not in mappings"
            )
        raw_transforms = _mapping(raw_transforms, f"{path}: transforms {semantic_path!r}")
        for raw_reference, raw_specification in raw_transforms.items():
            if raw_reference not in mappings[semantic_path]:
                raise MappingSchemaError(
                    f"{path}: transform raw reference {raw_reference!r} is not mapped under "
                    f"{semantic_path!r}"
                )
            specification = _mapping(
                raw_specification, f"{path}: transform {semantic_path!r} {raw_reference!r}"
            )
            _allowed_keys(
                specification, TRANSFORM_KEYS,
                f"{path}: transform {semantic_path!r} {raw_reference!r}",
            )
            if "count_scope" in specification and (
                not semantic_path.startswith("summary@")
                or semantic_path.partition(".")[2] != "detection_count"
                or specification["count_scope"] != "snapshot"
            ):
                raise MappingSchemaError(
                    f"{path}: count_scope must be 'snapshot' on a summary detection_count mapping"
                )
            if "bit_test" in specification:
                where = f"{path}: transform {semantic_path!r} {raw_reference!r} bit_test"
                bit_test = _mapping(specification["bit_test"], where)
                _allowed_keys(bit_test, {"mask"}, where)
                if type(bit_test.get("mask")) is not int or bit_test["mask"] <= 0:
                    raise MappingSchemaError(f"{where} mask must be a positive integer, not a Boolean")
                if {"type", "map", "default", "factor", "index"} & specification.keys():
                    raise MappingSchemaError(f"{where} is a standalone transform, not a transform pipeline")
            if "uncertainty_guard" in specification:
                where = f"{path}: transform {semantic_path!r} {raw_reference!r} uncertainty_guard"
                if not semantic_path.endswith(".error"):
                    raise MappingSchemaError(f"{where} is allowed only on .error uncertainty leaves")
                guard = _mapping(specification["uncertainty_guard"], where)
                _allowed_keys(guard, {"field", "index", "invalid_values", "invalid_bits"}, where)
                field = _nonempty_string(guard.get("field"), f"{where} field")
                if field != field.strip() or "#" in field:
                    raise MappingSchemaError(f"{where} field must be row-relative, without a payload qualifier")
                required_row_fields.append((raw_reference, field))
                if ("invalid_values" in guard) == ("invalid_bits" in guard):
                    raise MappingSchemaError(f"{where} requires exactly one of invalid_values or invalid_bits")
                if "index" in guard and (type(guard["index"]) is not int or guard["index"] < 0):
                    raise MappingSchemaError(f"{where} index must be a non-negative integer")
                if "invalid_bits" in guard:
                    if type(guard["invalid_bits"]) is not int or guard["invalid_bits"] <= 0 or "index" in guard:
                        raise MappingSchemaError(f"{where} invalid_bits must be a positive integer bit mask, without index")
                else:
                    codes = guard["invalid_values"]
                    if (not isinstance(codes, list) or not codes
                        or any(code is None or not isinstance(code, (str, int, float, bool)) for code in codes)
                        or len(set(codes)) != len(codes)):
                        raise MappingSchemaError(f"{where} invalid_values must be a non-empty list of distinct scalar codes")
            if "requires_match" in specification:
                where = f"{path}: transform {semantic_path!r} {raw_reference!r} requires_match"
                guard = _mapping(specification["requires_match"], where)
                _allowed_keys(guard, {"field", "pattern"}, where)
                field = _nonempty_string(guard.get("field"), f"{where} field")
                if field != field.strip() or "#" in field:
                    raise MappingSchemaError(f"{where} field must be row-relative, without a payload qualifier")
                pattern = _nonempty_string(guard.get("pattern"), f"{where} pattern")
                try:
                    re.compile(pattern)
                except re.error as error:
                    raise MappingSchemaError(f"{where} pattern must compile: {error}") from error
                required_row_fields.append((raw_reference, field))
            for key in ("requires", "requires_missing"):
                if key not in specification:
                    continue
                required = specification[key]
                if (
                    not isinstance(required, list)
                    or not required
                    or any(
                        not isinstance(field, str) or not field.strip()
                        or field != field.strip() or "#" in field
                        for field in required
                    )
                    or len(set(required)) != len(required)
                ):
                    raise MappingSchemaError(
                        f"{path}: transform {key} must be a non-empty list of unique "
                        "row-relative raw field names (no payload qualifier)"
                    )
                required_row_fields.extend((raw_reference, field) for field in required)
            transform_type = specification.get("type")
            if transform_type is not None and transform_type not in TRANSFORM_TYPES:
                raise MappingSchemaError(
                    f"{path}: transform type must be one of {sorted(TRANSFORM_TYPES)}"
                )
            if transform_type == "value_map" and "map" not in specification:
                raise MappingSchemaError(f"{path}: value_map transform requires 'map'")
            if transform_type == "tns_discovery_datetime" and (
                not semantic_path.endswith(".time.discovery_date")
                or len(specification.get("requires", ())) != 1
                or specification.get("skip_null") is not True
            ):
                raise MappingSchemaError(
                    f"{path}: tns_discovery_datetime requires one same-row MJD field in "
                    "'requires', skip_null: true, and a time.discovery_date target"
                )
            if transform_type == "inverse_variance_to_error":
                factor = specification.get("factor")
                if type(factor) not in (int, float) or not 0 < factor < math.inf:
                    raise MappingSchemaError(
                        f"{path}: inverse_variance_to_error requires a finite positive 'factor'"
                    )
            if transform_type == "scale" and "factor" not in specification:
                raise MappingSchemaError(f"{path}: scale transform requires 'factor'")
            if transform_type == "string_character" and "index" not in specification:
                raise MappingSchemaError(f"{path}: string_character transform requires 'index'")
            if "index" in specification and (
                transform_type != "string_character" or type(specification["index"]) is not int
                or specification["index"] < 0
            ):
                raise MappingSchemaError(f"{path}: index must be a non-negative integer on string_character transforms only")
            if "object_key" in specification:
                _nonempty_string(
                    specification["object_key"],
                    f"{path}: transform {semantic_path!r} {raw_reference!r} object_key",
                )
            if "factor" in specification and (
                isinstance(specification["factor"], bool)
                or not isinstance(specification["factor"], (int, float))
            ):
                raise MappingSchemaError(f"{path}: transform factor must be numeric")
            if "map" in specification and not isinstance(specification["map"], dict):
                raise MappingSchemaError(f"{path}: transform map must be a mapping")
            if "default" in specification and not (
                specification["default"] is None
                or isinstance(specification["default"], (str, int, float, bool))
            ):
                raise MappingSchemaError(f"{path}: transform default must be scalar or null")
            for flag in ("skip_null", "skip_empty"):
                if flag in specification and not isinstance(specification[flag], bool):
                    raise MappingSchemaError(f"{path}: transform {flag} must be boolean")
            if "note" in specification and not isinstance(specification["note"], str):
                raise MappingSchemaError(f"{path}: transform note must be a string")

    _validate_endpoints(path.with_name("endpoints.yaml"), endpoints_used)
    unmapped_references = _validate_unmapped(
        path.with_name("unmapped_fields.yaml"), broker, origin, payloads
    )
    known_references = mapped_references | unmapped_references
    for raw_reference, field in required_row_fields:
        payload_key = raw_reference.split("#", 1)[0]
        if f"{payload_key}#{field}" not in known_references:
            raise MappingSchemaError(
                f"{path}: transform {raw_reference!r} requires unknown raw field "
                f"{field!r} in the same payload row {payload_key!r}; declare it in "
                "mappings or unmapped_fields for that payload"
            )
    overlap = mapped_references & unmapped_references
    if overlap:
        raise MappingSchemaError(
            f"{path}: references cannot be both mapped and unmapped: "
            f"{', '.join(sorted(overlap))}"
        )


def _is_legacy(path: Path) -> bool:
    document = _load_yaml(path)
    return not isinstance(document, dict) or "payloads" not in document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("path", nargs="?", type=Path)
    group.add_argument("--all", action="store_true", dest="validate_all")
    args = parser.parse_args(argv)
    paths = (sorted((Path(__file__).parents[1] / "providers").glob("*/*/mappings.yaml"))
             if args.validate_all else [args.path])
    failed = False
    for path in paths:
        try:
            if args.validate_all and _is_legacy(path):
                print(f"SKIPPED {path}: legacy schema without payloads")
                continue
            validate_mapping_file(path)
            print(f"PASSED {path}")
        except MappingSchemaError as exc:
            failed = True
            print(f"ERROR {path}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
