"""Compile data-layer providers into an internal capability graph.

The graph describes both what provider responses can produce and which semantic
constraints provider request parameters can express. Request-side semantics are
always grounded in the same ontology paths used by response mappings.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
import hashlib
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import yaml

from ..paths import PROVIDERS_ROOT
from ..execution.models import validate_output_warnings
from . import safe_load_yaml
from .terminal_values import prepare_terminal_values
from .recipes import (
    LatestSelectionCapability, RecipeCapability, RecipeParameter, RecipeRegistryError, load_provider_capabilities,
)


class CapabilityGraphError(ValueError):
    """Raised when registry files cannot form a consistent capability graph."""


@dataclass(frozen=True)
class EndpointCapability:
    broker: str
    origin: str
    endpoint: str
    path: str
    method: str
    operation_types: tuple[str, ...]
    params: tuple[str, ...]
    server_filters: tuple[str, ...]
    projection_param: str | None
    supports_projection: bool
    output_type: str | None
    binding_roles: tuple[str, ...] = ()
    collection_binding_roles: tuple[str, ...] = ()
    output_format_params: tuple[str, ...] = ()
    # Required caller inputs after parameter and transport defaults are applied.
    required_params: tuple[str, ...] = ()
    data_availability: str | None = None


@dataclass(frozen=True)
class PayloadCapability:
    broker: str
    origin: str
    payload_key: str
    endpoint: str
    path: str
    partition_mode: str | None = None
    partition_field: str | None = None


@dataclass(frozen=True)
class FieldMappingCapability:
    broker: str
    origin: str
    semantic_path: str
    semantic_record_type: str
    relative_field_path: str
    payload_key: str
    raw_field: str
    raw_ref: str
    endpoint: str
    payload_path: str
    count_scope: str | None = None


@lru_cache(maxsize=32)
def declared_collection_products(fields):
    """Index possible root arrays by qualified product, independent of data.

    Callers restrict fields to the applicable route/payload before indexing. A
    declared array remains eligible even if absent or empty in a particular row.
    """
    products = {}
    for field in fields:
        noun, _, qualifiers = field.semantic_record_type.partition("@")
        producer, _, channel = qualifiers.partition(":")
        key = noun, producer or None, channel or field.broker, field.origin
        products.setdefault(key, set()).add(field.relative_field_path.split(".", 1)[0])
    return tuple((*key, frozenset(arrays)) for key, arrays in products.items())


@dataclass(frozen=True)
class TransformCapability:
    broker: str
    origin: str
    semantic_path: str
    raw_ref: str
    transform_type: str
    transform_map: Mapping[Any, Any] | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "transform_map", _freeze_transform_value(self.transform_map))


def _freeze_transform_value(value: Any) -> Any:
    """Freeze YAML containers left inside otherwise frozen graph declarations."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_transform_value(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_transform_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_transform_value(item) for item in value)
    return value


@dataclass(frozen=True)
class SemanticRecordCapability:
    broker: str
    origin: str
    semantic_record_type: str
    endpoints: tuple[str, ...]
    fields: tuple[str, ...]


@dataclass(frozen=True)
class RequestConstraintCapability:
    """Ontology meaning of a server parameter or an intrinsic endpoint selector."""

    broker: str
    origin: str
    endpoint: str
    parameter: str | None
    semantic_path: str
    operator: str
    values: tuple[Any, ...] | None = None
    # False means the filter is a candidate superset, requiring local recheck.
    exact: bool = True
    # Optional physical SQL representation, authored beside semantic bindings.
    sql_column: str | None = None
    sql_subtract: float = 0
    sql_order_by: str | None = None
    # Structured numeric query representation; no raw query language in IR.
    elasticsearch_field: str | None = None
    elasticsearch_identity: str | None = None
    # Physical constants sent whenever this binding is realized.
    params: tuple[RecipeParameter, ...] = ()


@dataclass(frozen=True)
class CapabilityGraph:
    endpoint_capabilities: tuple[EndpointCapability, ...]
    payload_capabilities: tuple[PayloadCapability, ...]
    field_mapping_capabilities: tuple[FieldMappingCapability, ...]
    transform_capabilities: tuple[TransformCapability, ...]
    semantic_record_capabilities: tuple[SemanticRecordCapability, ...]
    request_constraint_capabilities: tuple[RequestConstraintCapability, ...] = ()
    recipe_capabilities: tuple[RecipeCapability, ...] = ()
    latest_selection_capabilities: tuple[LatestSelectionCapability, ...] = ()

    def latest_selection_for(
        self, broker: str, origin: str, endpoint: str,
    ) -> LatestSelectionCapability | None:
        return next((
            item for item in self.latest_selection_capabilities
            if (item.broker, item.origin, item.endpoint) == (broker, origin, endpoint)
        ), None)

    def query_recipes(
        self,
        *,
        broker: str | None = None,
        origin: str | None = None,
        op: str | None = None,
    ) -> tuple[RecipeCapability, ...]:
        """Return declarations without selecting, ranking, or proving feasibility."""
        return tuple(
            recipe for recipe in self.recipe_capabilities
            if (broker is None or recipe.broker == broker)
            and (origin is None or recipe.origin == origin)
            and (op is None or recipe.op == op)
        )

    def endpoints_for(self, broker: str, origin: str) -> tuple[EndpointCapability, ...]:
        return tuple(
            item for item in self.endpoint_capabilities
            if item.broker == broker and item.origin == origin
        )

    def query_endpoints(
        self,
        *,
        broker: str | None = None,
        origin: str | None = None,
        operation_type: str | None = None,
        semantic_record_noun: str | None = None,
    ) -> tuple[EndpointCapability, ...]:
        """Return endpoints satisfying every supplied registry constraint."""
        matches = []
        for endpoint in self.endpoint_capabilities:
            if broker is not None and endpoint.broker != broker:
                continue
            if origin is not None and endpoint.origin != origin:
                continue
            if operation_type is not None and operation_type not in endpoint.operation_types:
                continue
            if semantic_record_noun is not None and not any(
                record.broker == endpoint.broker
                and record.origin == endpoint.origin
                and endpoint.endpoint in record.endpoints
                and semantic_record_noun_matches(
                    record.semantic_record_type, semantic_record_noun
                )
                for record in self.semantic_record_capabilities
            ):
                continue
            matches.append(endpoint)
        return tuple(matches)

    def query_records(
        self,
        *,
        broker: str | None = None,
        origin: str | None = None,
        semantic_record_noun: str | None = None,
    ) -> tuple[SemanticRecordCapability, ...]:
        return tuple(
            record for record in self.semantic_record_capabilities
            if (broker is None or record.broker == broker)
            and (origin is None or record.origin == origin)
            and (
                semantic_record_noun is None
                or semantic_record_noun_matches(
                    record.semantic_record_type, semantic_record_noun
                )
            )
        )

    @cached_property
    def _fields_by_source_and_noun(self):
        index = {}
        for field in self.field_mapping_capabilities:
            key = field.origin, field.broker, canonical_semantic_noun(field.semantic_record_type)
            index.setdefault(key, []).append(field)
        return MappingProxyType({key: tuple(fields) for key, fields in index.items()})

    def fields_for_source(self, origin: str, broker: str, noun: str) -> tuple[FieldMappingCapability, ...]:
        """Look up possible fields across endpoints of one broker/survey pair."""
        return self._fields_by_source_and_noun.get((origin, broker, noun), ())

    def fields_for_record(self, semantic_record_type: str) -> tuple[FieldMappingCapability, ...]:
        return tuple(
            item for item in self.field_mapping_capabilities
            if item.semantic_record_type == semantic_record_type
        )

    def fields_for_endpoint(
        self,
        broker: str,
        origin: str,
        endpoint: str,
        *,
        semantic_record_noun: str | None = None,
    ) -> tuple[FieldMappingCapability, ...]:
        """Return mapped field evidence for exactly one physical endpoint.

        Provider-level record fields may combine several endpoints. Keep the
        endpoint, payload, and qualified semantic path on each returned mapping
        so callers cannot mistake that union for one call's outputs. A mapping
        describes a possible output, not guaranteed presence in every response
        or under every projection.
        """
        return tuple(
            item for item in self.field_mapping_capabilities
            if item.broker == broker
            and item.origin == origin
            and item.endpoint == endpoint
            and (
                semantic_record_noun is None
                or semantic_record_noun_matches(
                    item.semantic_record_type, semantic_record_noun
                )
            )
        )

    def records_for_endpoint(
        self, broker: str, origin: str, endpoint: str
    ) -> tuple[SemanticRecordCapability, ...]:
        return tuple(
            item for item in self.semantic_record_capabilities
            if item.broker == broker
            and item.origin == origin
            and endpoint in item.endpoints
        )

    def transforms_for(
        self, semantic_path: str, raw_ref: str | None = None
    ) -> tuple[TransformCapability, ...]:
        return tuple(
            item for item in self.transform_capabilities
            if item.semantic_path == semantic_path
            and (raw_ref is None or item.raw_ref == raw_ref)
        )

    def request_constraints_for(
        self, broker: str, origin: str, endpoint: str
    ) -> tuple[RequestConstraintCapability, ...]:
        return tuple(
            item for item in self.request_constraint_capabilities
            if item.broker == broker
            and item.origin == origin
            and item.endpoint == endpoint
        )


def split_semantic_path(semantic_path: str) -> tuple[str, str]:
    record_type, separator, relative_path = semantic_path.partition(".")
    if not record_type:
        raise CapabilityGraphError("semantic path must not be empty")
    return record_type, relative_path if separator else ""


def canonical_semantic_noun(semantic_record_type: str) -> str:
    noun = semantic_record_type.partition("@")[0]
    if not noun:
        raise CapabilityGraphError("semantic record type must not be empty")
    return noun


def canonical_semantic_path(semantic_path: str) -> str:
    """Drop record qualifiers while preserving the ontology field path."""

    record_type, relative_path = split_semantic_path(semantic_path)
    noun = canonical_semantic_noun(record_type)
    return noun + (f".{relative_path}" if relative_path else "")


def semantic_record_noun_matches(semantic_record_type: str, noun: str) -> bool:
    return bool(noun) and canonical_semantic_noun(semantic_record_type) == noun


def _load_mapping(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as stream:
            value = safe_load_yaml(stream)
    except (OSError, yaml.YAMLError) as exc:
        raise CapabilityGraphError(f"{path}: cannot read YAML: {exc}") from exc
    if not isinstance(value, dict):
        raise CapabilityGraphError(f"{path}: document must be a mapping")
    return value


def _dict(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CapabilityGraphError(f"{where} must be a mapping")
    return value


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise CapabilityGraphError(f"{where} must be a list of strings")
    return tuple(sorted(value))


def _parameter_binding_roles(declaration: Any) -> tuple[str, ...]:
    """Return every canonical role declared for one physical parameter."""

    if not isinstance(declaration, dict):
        return ()
    roles: set[str] = set()
    direct = declaration.get("bind")
    if isinstance(direct, str):
        roles.add(direct)
    binding = declaration.get("binding")
    if isinstance(binding, dict):
        composite = binding.get("roles")
        if isinstance(composite, list):
            roles.update(role for role in composite if isinstance(role, str))
    return tuple(sorted(roles))


def build_capability_graph(registry_root: Path | str | None = None) -> CapabilityGraph:
    """Reuse an immutable graph while its provider and ontology bytes match.

    Hash names and content on every call, so edits, additions and deletions cannot
    reuse stale declarations, even when file sizes and timestamps are preserved.
    Recipes read the ontology for delivered-band validation; no execution or
    classifier policy is read by graph construction. Include all provider YAMLs
    conservatively. The bounded process-local cache retains no mutable graph data.
    """
    from ..semantic_model import semantic_paths

    root = (Path(registry_root) if registry_root is not None else PROVIDERS_ROOT).resolve()
    digest = hashlib.sha256()
    paths = [path for path in sorted(root.glob("*/*/*.yaml")) if path.is_file()]
    # Use the same source as SemanticPathModel.from_ontology, including overrides.
    paths.append(Path(semantic_paths.ONTOLOGY_PATH).resolve())
    for path in paths:
        try:
            digest.update(str(path).encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        except OSError as exc:
            raise CapabilityGraphError(f"{path}: cannot read declaration: {exc}") from exc
    return _build_capability_graph(root, digest.digest())


@lru_cache(maxsize=8)
def _build_capability_graph(root: Path, content_digest: bytes) -> CapabilityGraph:
    """Compile one content revision; content_digest is the cache key, not mtime."""
    endpoint_items: list[EndpointCapability] = []
    payload_items: list[PayloadCapability] = []
    field_items: list[FieldMappingCapability] = []
    transform_items: list[TransformCapability] = []
    recipe_providers: dict[Path, tuple[str, str, dict, dict]] = {}

    for request_path in sorted(root.glob("*/*/request_mappings.yaml")):
        if request_path.is_file():
            raise CapabilityGraphError(
                f"{request_path}: request_mappings.yaml is retired; move translations "
                "to predicate_bindings in provider capabilities.yaml"
            )

    mapping_paths = sorted(root.glob("*/*/mappings.yaml"))
    if not mapping_paths:
        raise CapabilityGraphError(f"{root}: no normalized mappings.yaml files found")

    from .mapping_schema import MappingSchemaError, validate_terminal_payload
    from alertissimo.data_layer.semantic_model import SemanticPathModel

    semantic_model = None
    for mapping_path in mapping_paths:
        endpoint_path = mapping_path.with_name("endpoints.yaml")
        unmapped_path = mapping_path.with_name("unmapped_fields.yaml")
        if not endpoint_path.is_file() or not unmapped_path.is_file():
            raise CapabilityGraphError(
                f"{mapping_path.parent}: endpoints.yaml and unmapped_fields.yaml are required"
            )
        mappings_doc = _load_mapping(mapping_path)
        endpoints_doc = _load_mapping(endpoint_path)
        _load_mapping(unmapped_path)

        broker = mappings_doc.get("broker")
        origin = mappings_doc.get("origin")
        if not isinstance(broker, str) or not isinstance(origin, str):
            raise CapabilityGraphError(f"{mapping_path}: broker and origin must be strings")
        if endpoints_doc.get("broker") != broker or endpoints_doc.get("origin") != origin:
            raise CapabilityGraphError(f"{endpoint_path}: broker/origin do not match mappings.yaml")

        endpoint_defs = _dict(endpoints_doc.get("endpoints"), f"{endpoint_path}: endpoints")
        transport_defaults = _dict(
            endpoints_doc.get("transport_defaults") or {}, f"{endpoint_path}: transport_defaults"
        )
        provider_fixed_params = _dict(
            transport_defaults.get("fixed_params", {}), f"{endpoint_path}: fixed_params"
        )
        recipe_providers[mapping_path.parent] = (
            broker, origin, endpoint_defs, transport_defaults,
        )
        for endpoint, raw_spec in endpoint_defs.items():
            if not isinstance(endpoint, str):
                raise CapabilityGraphError(f"{endpoint_path}: endpoint names must be strings")
            spec = _dict(raw_spec, f"{endpoint_path}: endpoint {endpoint!r}")
            transport = spec.get("transport", {})
            transport = _dict(transport, f"{endpoint_path}: endpoint {endpoint!r} transport")
            method = spec.get("method", transport.get("method", ""))
            path = spec.get("path", transport.get("method", endpoint))
            if not isinstance(method, str) or not isinstance(path, str):
                raise CapabilityGraphError(f"{endpoint_path}: endpoint {endpoint!r} path/method must be strings")
            params = _dict(spec.get("params", {}), f"{endpoint_path}: endpoint {endpoint!r} params")
            projection = _dict(
                spec.get("projection", {}), f"{endpoint_path}: endpoint {endpoint!r} projection"
            )
            supports_projection = projection.get("supports_columns", False)
            projection_param = projection.get("param") if supports_projection else None
            if not isinstance(supports_projection, bool):
                raise CapabilityGraphError(f"{endpoint_path}: projection support must be boolean")
            if supports_projection and not isinstance(projection_param, str):
                raise CapabilityGraphError(f"{endpoint_path}: projected endpoint requires a param")
            output = _dict(spec.get("output", {}), f"{endpoint_path}: endpoint {endpoint!r} output")
            try:
                validate_output_warnings(
                    output.get("warnings", []), source=f"{endpoint_path}: {endpoint}.output.warnings",
                )
            except ValueError as error:
                raise CapabilityGraphError(str(error)) from error
            output_type = output.get("type")
            if output_type is not None and not isinstance(output_type, str):
                raise CapabilityGraphError(f"{endpoint_path}: output type must be a string")
            binding_roles = tuple(sorted({
                role
                for declaration in params.values()
                for role in _parameter_binding_roles(declaration)
            }))
            collection_binding_roles = tuple(sorted({
                role
                for declaration in params.values()
                if isinstance(declaration, dict)
                and isinstance(declaration.get("binding"), dict)
                and declaration["binding"].get("collection") is not None
                for role in _parameter_binding_roles(declaration)
            }))
            fixed_params = {
                **provider_fixed_params,
                **_dict(transport.get("fixed_params", {}), f"{endpoint_path}: endpoint {endpoint!r} fixed_params"),
            }
            endpoint_items.append(EndpointCapability(
                broker, origin, endpoint, path, method,
                _strings(spec.get("operation_types"), f"{endpoint_path}: operation_types"),
                tuple(sorted(params)),
                _strings(spec.get("server_filters"), f"{endpoint_path}: server_filters"),
                projection_param, supports_projection, output_type,
                binding_roles,
                collection_binding_roles,
                tuple(sorted(
                    name for name, declaration in params.items()
                    if isinstance(declaration, dict) and declaration.get("role") == "output_format"
                )),
                tuple(sorted(
                    name for name, declaration in params.items()
                    if isinstance(declaration, dict) and declaration.get("required")
                    and declaration.get("default") is None and name not in fixed_params
                )),
                data_availability=spec.get("data_availability"),
            ))

        payload_defs = _dict(mappings_doc.get("payloads"), f"{mapping_path}: payloads")
        payload_lookup: dict[str, tuple[str, str]] = {}
        for payload_key, raw_spec in payload_defs.items():
            spec = _dict(raw_spec, f"{mapping_path}: payload {payload_key!r}")
            endpoint = spec.get("endpoint", payload_key)
            payload_path = spec.get("path")
            if endpoint not in endpoint_defs:
                raise CapabilityGraphError(
                    f"{mapping_path}: payload {payload_key!r} uses unknown endpoint {endpoint!r}"
                )
            if not isinstance(payload_key, str) or not isinstance(payload_path, str):
                raise CapabilityGraphError(f"{mapping_path}: payload key/path must be strings")
            payload_lookup[payload_key] = (endpoint, payload_path)
            partition = _dict(spec.get("object_partition") or {}, f"{mapping_path}: payload {payload_key!r} partition")
            payload_items.append(PayloadCapability(
                broker, origin, payload_key, endpoint, payload_path,
                partition.get("mode"), partition.get("field"),
            ))

            if {"assembly", "terminal_values", "row_filter", "crossmatch_distance_tolerance_arcsec"} & spec.keys():
                if semantic_model is None:
                    semantic_model = SemanticPathModel.from_ontology()
                try:
                    validate_terminal_payload(spec, semantic_model, f"{mapping_path}: payload {payload_key!r}",
                                              endpoint_defs[endpoint])
                except MappingSchemaError as exc:
                    raise CapabilityGraphError(str(exc)) from exc
            if "assembly" in spec:
                assembly = spec["assembly"]
                record = assembly["record"]
                outputs = {
                    "identity.object_id": assembly["request_identity"],
                    "provenance.channel.science_version": assembly["version_field"],
                }
                for terminal in prepare_terminal_values(spec):
                    outputs.update(dict.fromkeys(terminal.paths(), terminal.value_field))
                for relative, raw_field in outputs.items():
                    field_items.append(FieldMappingCapability(
                        broker, origin, f"{record}.{relative}", record, relative,
                        payload_key, raw_field, f"{payload_key}#{raw_field}", endpoint, payload_path,
                    ))

        mappings = _dict(mappings_doc.get("mappings"), f"{mapping_path}: mappings")
        transforms = _dict(mappings_doc.get("transforms", {}), f"{mapping_path}: transforms")
        for semantic_path, refs in mappings.items():
            if not isinstance(semantic_path, str) or not isinstance(refs, list) or not refs:
                raise CapabilityGraphError(f"{mapping_path}: invalid mapping {semantic_path!r}")
            record_type, relative_path = split_semantic_path(semantic_path)
            specifications = _dict(transforms.get(semantic_path, {}), f"{mapping_path}: transform {semantic_path!r}")
            for raw_ref in refs:
                if not isinstance(raw_ref, str) or raw_ref.count("#") != 1:
                    raise CapabilityGraphError(
                        f"{mapping_path}: mapping ref {raw_ref!r} must be payload#field"
                    )
                payload_key, raw_field = raw_ref.split("#")
                if not payload_key or not raw_field:
                    raise CapabilityGraphError(
                        f"{mapping_path}: mapping ref {raw_ref!r} must have non-empty parts"
                    )
                if payload_key not in payload_lookup:
                    raise CapabilityGraphError(
                        f"{mapping_path}: mapping ref {raw_ref!r} uses unknown payload"
                    )
                endpoint, payload_path = payload_lookup[payload_key]
                specification = _dict(specifications.get(raw_ref, {}), f"{mapping_path}: transform {raw_ref!r}")
                field_items.append(FieldMappingCapability(
                    broker, origin, semantic_path, record_type, relative_path,
                    payload_key, raw_field, raw_ref, endpoint, payload_path,
                    count_scope=specification.get("count_scope"),
                ))

        for semantic_path, raw_transforms in transforms.items():
            if semantic_path not in mappings:
                raise CapabilityGraphError(
                    f"{mapping_path}: transform path {semantic_path!r} is not mapped"
                )
            raw_transforms = _dict(raw_transforms, f"{mapping_path}: transform {semantic_path!r}")
            for raw_ref, raw_spec in raw_transforms.items():
                if raw_ref not in mappings[semantic_path]:
                    raise CapabilityGraphError(
                        f"{mapping_path}: transform ref {raw_ref!r} is not mapped under {semantic_path!r}"
                    )
                spec = _dict(raw_spec, f"{mapping_path}: transform {raw_ref!r}")
                transform_type = spec.get("type")
                transform_map = spec.get("map")
                if transform_type is None:
                    continue
                if not isinstance(transform_type, str):
                    raise CapabilityGraphError(f"{mapping_path}: transform type must be a string")
                if transform_map is not None and not isinstance(transform_map, dict):
                    raise CapabilityGraphError(f"{mapping_path}: transform map must be a mapping")
                transform_items.append(TransformCapability(
                    broker, origin, semantic_path, raw_ref, transform_type,
                    dict(transform_map) if transform_map is not None else None,
                ))

    endpoint_items.sort(key=lambda x: (x.broker, x.origin, x.endpoint))
    payload_items.sort(key=lambda x: (x.broker, x.origin, x.payload_key, x.endpoint))
    field_items.sort(key=lambda x: (
        x.broker, x.origin, x.semantic_record_type, x.semantic_path, x.raw_ref, x.payload_key
    ))
    transform_items.sort(key=lambda x: (x.broker, x.origin, x.semantic_path, x.raw_ref))

    grouped: dict[tuple[str, str, str], tuple[set[str], set[str]]] = {}
    for field in field_items:
        endpoints, fields = grouped.setdefault(
            (field.broker, field.origin, field.semantic_record_type), (set(), set())
        )
        endpoints.add(field.endpoint)
        fields.add(field.relative_field_path)
    record_items = tuple(
        SemanticRecordCapability(broker, origin, record_type, tuple(sorted(endpoints)), tuple(sorted(fields)))
        for (broker, origin, record_type), (endpoints, fields) in sorted(grouped.items())
    )
    graph = CapabilityGraph(
        tuple(endpoint_items), tuple(payload_items), tuple(field_items),
        tuple(transform_items), record_items,
    )
    request_items: list[RequestConstraintCapability] = []
    recipes, selections = [], []
    for recipe_path in sorted(root.glob("*/*/capabilities.yaml")):
        if recipe_path.parent not in recipe_providers:
            raise CapabilityGraphError(f"{recipe_path}: no normalized provider contracts")
        broker, origin, endpoint_defs, transport_defaults = recipe_providers[recipe_path.parent]
        try:
            provider = load_provider_capabilities(
                recipe_path, graph, endpoint_defs, broker=broker, origin=origin,
                transport_defaults=transport_defaults,
            )
            recipes.extend(provider.recipes)
            request_items.extend(provider.predicate_bindings)
            selections.extend(provider.latest_selections)
        except RecipeRegistryError as exc:
            raise CapabilityGraphError(str(exc)) from exc
    return replace(
        graph, recipe_capabilities=tuple(recipes),
        latest_selection_capabilities=tuple(selections),
        request_constraint_capabilities=tuple(sorted(
            request_items,
            key=lambda x: (x.broker, x.origin, x.endpoint, x.parameter, x.semantic_path),
        )),
    )


__all__ = [
    "CapabilityGraph", "CapabilityGraphError", "EndpointCapability",
    "FieldMappingCapability", "PayloadCapability", "RequestConstraintCapability",
    "SemanticRecordCapability", "TransformCapability", "build_capability_graph",
    "RecipeCapability",
    "canonical_semantic_noun", "canonical_semantic_path",
    "semantic_record_noun_matches", "split_semantic_path",
]
