"""Compile provider-local call recipes; never select or execute a recipe.

IR models validate operation/path references, endpoint contracts own encoding,
and endpoint-specific mappings supply possible output evidence. The resulting
immutable declarations deliberately make no feasibility or ranking decision.
"""

from __future__ import annotations

import inspect
import math
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, Any, Mapping, get_args, get_origin, Literal

import yaml
from pydantic import BaseModel, ValidationError

from . import safe_load_yaml

from ..transforms.request import (
    RequestTransformError, binding_roles, load_binding_adapter, time_binding_bounds,
    time_context_declaration,
)

if TYPE_CHECKING:
    from .capability_graph import (
        CapabilityGraph, FieldMappingCapability, RequestConstraintCapability,
    )


class RecipeRegistryError(ValueError):
    """A provider recipe contradicts its IR or physical registry references."""


@dataclass(frozen=True)
class StepValueSource:
    path: tuple[str, ...]


@dataclass(frozen=True)
class CallValueSource:
    call_index: int
    semantic_path: str


@dataclass(frozen=True)
class ConstantValueSource:
    value: Any


@dataclass(frozen=True)
class EncoderValueSource:
    """Named operands of an encoder already declared on the physical parameter."""

    inputs: tuple[tuple[str, StepValueSource | CallValueSource], ...]


@dataclass(frozen=True)
class RecipeParameter:
    parameter: str
    source: StepValueSource | CallValueSource | ConstantValueSource | EncoderValueSource


@dataclass(frozen=True)
class LatestSelectionCapability:
    """Admit complete local ranking, optionally with an explicit newest-first claim."""

    broker: str
    origin: str
    endpoint: str
    path: str
    params: tuple[RecipeParameter, ...]
    call_index: int = 0
    discovery_identity: str = ""
    evidence_identity: str = ""
    recency_field: str = ""
    history: TimeSelectionCapability | None = None
    discovery_partition: str | None = None
    evidence_partition: str | None = None
    order: Literal["newest_first"] | None = None
    time_scale: Literal["utc", "tai"] = "utc"


@dataclass(frozen=True)
class SqlJoinCapability:
    """Authored equality to a unique object key, never a free SQL expression."""

    left: str
    right: str


@dataclass(frozen=True)
class RecipeCall:
    endpoint: str
    required: bool
    params: tuple[RecipeParameter, ...]
    # Possible mapped fields, not guaranteed presence or a projection proof.
    outputs: tuple[FieldMappingCapability, ...]
    # Only the candidate discovery call may consume the SearchStep predicate.
    predicate_bindings: tuple[RequestConstraintCapability, ...] = ()
    latest_selection: LatestSelectionCapability | None = None
    sql_join: SqlJoinCapability | None = None
    # Delivery does not establish completeness. Keep endpoint declarations frozen.
    delivered_bands: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class TimeSelectionCapability:
    """Provider-authored evidence for one candidate-time selection."""

    mode: str
    method: str
    call_index: int
    payload: str
    complete: bool
    time_scale: str
    payload_path: str = ""
    required_payload_paths: tuple[tuple[int, str], ...] = ()
    response_identity: str | None = None
    target_parameter: str | None = None
    target_collection: str | None = None
    detection_identity: str | None = None
    reduction: str | None = None


@dataclass(frozen=True)
class RecipeCapability:
    broker: str
    origin: str
    op: str
    alternative_index: int
    calls: tuple[RecipeCall, ...]
    # Input identity namespace; output record families still come from mappings.
    target_kind: str | None = None
    time_selection: TimeSelectionCapability | None = None
    latest_selection: LatestSelectionCapability | None = None


@dataclass(frozen=True)
class ProviderCapabilities:
    recipes: tuple[RecipeCapability, ...]
    predicate_bindings: tuple[RequestConstraintCapability, ...]
    latest_selections: tuple[LatestSelectionCapability, ...] = ()


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RecipeRegistryError(f"{where}: must be a mapping")
    if any(not isinstance(key, str) for key in value):
        raise RecipeRegistryError(f"{where}: keys must be strings")
    return value


def _keys(value: dict, allowed: set[str], required: set[str], where: str) -> None:
    unknown, missing = set(value) - allowed, required - set(value)
    if unknown or missing:
        raise RecipeRegistryError(
            f"{where}: unknown keys {sorted(unknown)}; missing keys {sorted(missing)}"
        )


def _step_models() -> dict[str, type[BaseModel]]:
    # Lazy: registries without recipes retain their current import footprint.
    from alertissimo.orchestration.ir.steps import RetrievePopulationStep, StepUnion

    union = get_args(StepUnion)[0]
    models = {
        op: model
        for model in get_args(union)
        for op in get_args(model.model_fields["op"].annotation)
    }
    models.update(dict.fromkeys(("lookup", "semantic_search", "cone_search", "sql_query"), RetrievePopulationStep))
    return models


def _model_types(annotation: Any) -> tuple[type[BaseModel], ...]:
    if get_origin(annotation) is Annotated:
        return _model_types(get_args(annotation)[0])
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return (annotation,)
    # Only optional model fields are traversable; collections/dicts are not.
    args = get_args(annotation)
    if type(None) in args:
        return tuple(
            model for arg in args if arg is not type(None)
            for model in _model_types(arg)
        )
    return ()


def _step_source(value: str, model: type[BaseModel], where: str) -> StepValueSource:
    if value in {"candidate.summary.position.ra", "candidate.summary.position.dec"}:
        if model.model_fields.get("op") is None or "get_crossmatch" not in get_args(model.model_fields["op"].annotation):
            raise RecipeRegistryError(f"{where}: candidate positions are supported only by get_crossmatch")
        return StepValueSource(tuple(value.split(".")))
    prefix, separator, relative = value.partition(".")
    path = tuple(relative.split("."))
    if prefix != "step" or not separator or any(not part.isidentifier() for part in path):
        raise RecipeRegistryError(f"{where}: expected a direct step field path")
    from alertissimo.orchestration.ir.steps import RetrievePopulationStep
    # Registry input roles for population acquisition are projections of where.
    if model is RetrievePopulationStep and path in {("ra",), ("dec",), ("radius",), ("time_context",), ("query",), ("selection", "latest")}:
        return StepValueSource(path)
    current = model
    for index, part in enumerate(path):
        field = current.model_fields.get(part)
        if field is None:
            raise RecipeRegistryError(f"{where}: unknown IR field {value!r}")
        if index < len(path) - 1:
            models = _model_types(field.annotation)
            if len(models) != 1:
                raise RecipeRegistryError(f"{where}: IR path cannot traverse {part!r}")
            current = models[0]
    return StepValueSource(path)


def _source(
    value: Any, model: type[BaseModel], calls: list[RecipeCall], where: str
) -> StepValueSource | CallValueSource:
    if isinstance(value, str):
        return _step_source(value, model, where)
    reference = _mapping(value, where)
    _keys(reference, {"call", "path"}, {"call", "path"}, where)
    index, path = reference["call"], reference["path"]
    if type(index) is not int or not 0 <= index < len(calls):
        raise RecipeRegistryError(f"{where}: call must reference an earlier call")
    if path != "summary.identity.object_id":
        raise RecipeRegistryError(f"{where}: only summary.identity.object_id dependencies are supported")
    if not any(
        item.semantic_record_type.partition("@")[0] == "summary"
        and item.relative_field_path == "identity.object_id"
        for item in calls[index].outputs
    ):
        raise RecipeRegistryError(f"{where}: earlier call does not map {path!r}")
    return CallValueSource(index, path)


def _encoder(declaration: dict, where: str) -> tuple[tuple[str, ...], str | None]:
    binding = _mapping(declaration.get("binding") or {}, f"{where} binding")
    try:
        roles = binding_roles(declaration)
    except RequestTransformError as exc:
        reason = "invalid encoder roles" if binding.get("roles") is not None else "invalid bind role"
        raise RecipeRegistryError(f"{where}: {reason}: {exc}") from exc
    adapter = binding.get("adapter")
    if len(roles) > 1 and adapter is None:
        raise RecipeRegistryError(f"{where}: multiple operands require an adapter")
    collection = binding.get("collection")
    if collection not in (None, "csv", "adapter"):
        raise RecipeRegistryError(f"{where}: unsupported collection encoding")
    if collection == "adapter" and adapter is None:
        raise RecipeRegistryError(f"{where}: adapter collection requires an adapter")
    limit = binding.get("max_items")
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise RecipeRegistryError(f"{where}: max_items must be a positive integer")
    if adapter is not None:
        options = _mapping(binding.get("adapter_options", {}), f"{where} adapter_options")
        if not isinstance(adapter, str) or set(roles).intersection(options):
            raise RecipeRegistryError(f"{where}: invalid adapter operands/options")
        try:
            function = load_binding_adapter(adapter)
            inspect.signature(function).bind(**dict.fromkeys(roles), **options)
            if "time_scale" in options:
                from ..transforms.temporal import validate_time_scale
                validate_time_scale(options["time_scale"])
        except (RequestTransformError, TypeError, ValueError) as exc:
            raise RecipeRegistryError(f"{where}: incompatible encoder: {exc}") from exc
    if "time_context" in binding:
        try:
            alternate = time_context_declaration(declaration)
            _encoder(alternate, where)
            time_binding_bounds(alternate)
        except (RequestTransformError, TypeError, ValueError) as exc:
            raise RecipeRegistryError(f"{where}: invalid SQL time_context encoder: {exc}") from exc
    return roles, adapter


def _constant(value: Any, declaration: dict, where: str) -> ConstantValueSource:
    """Validate an already-physical constant without invoking a value encoder."""
    kind = declaration.get("type")
    expected = {
        "string": lambda item: isinstance(item, str),
        "integer": lambda item: type(item) is int,
        "number": lambda item: type(item) is int or (type(item) is float and math.isfinite(item)),
        "boolean": lambda item: type(item) is bool,
        "dict": lambda item: isinstance(item, dict),
        "array": lambda item: isinstance(item, list),
    }
    if kind is not None and (
        not isinstance(kind, str) or kind not in expected or not expected[kind](value)
    ):
        raise RecipeRegistryError(f"{where}: constant does not match physical type {kind!r}")
    if "enum" in declaration:
        enum = declaration["enum"]
        if not isinstance(enum, list) or value not in enum:
            raise RecipeRegistryError(f"{where}: constant is outside the parameter enum")
    return ConstantValueSource(_freeze_literal(value, where))


def _freeze_literal(value: Any, where: str) -> Any:
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    if isinstance(value, list):
        return tuple(_freeze_literal(item, where) for item in value)
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return MappingProxyType({
            key: _freeze_literal(item, where) for key, item in value.items()
        })
    raise RecipeRegistryError(f"{where}: constants must be finite JSON-compatible values")


def _parameter(
    name: str, raw: Any, declaration: dict, model: type[BaseModel],
    calls: list[RecipeCall], where: str,
) -> RecipeParameter:
    assignment = _mapping(raw, where)
    if set(assignment) not in ({"from"}, {"value"}):
        raise RecipeRegistryError(f"{where}: specify exactly one of from or value")
    roles, adapter = _encoder(declaration, where)
    if "value" in assignment:
        return RecipeParameter(name, _constant(assignment["value"], declaration, where))
    value = assignment["from"]
    if value == "step.time_context":
        declaration = time_context_declaration(declaration)
        roles, adapter = _encoder(declaration, where)
    if isinstance(value, dict) and not set(value).intersection({"call", "path"}):
        if adapter is None or set(value) != set(roles):
            raise RecipeRegistryError(f"{where}: encoder inputs must match declared operands")
        source = EncoderValueSource(tuple(
            (role, _source(value[role], model, calls, where)) for role in roles
        ))
    else:
        if len(roles) > 1:
            raise RecipeRegistryError(f"{where}: composite encoder requires named inputs")
        source = _source(value, model, calls, where)
    sources = (
        tuple(item for _, item in source.inputs)
        if isinstance(source, EncoderValueSource) else (source,)
    )
    for item in sources:
        if isinstance(item, StepValueSource) and item.path[:1] == ("candidate",):
            if isinstance(source, EncoderValueSource) or roles != (item.path[-1],):
                raise RecipeRegistryError(f"{where}: candidate position requires its matching direct ra/dec binding")
    temporal_sources = tuple(
        item for item in sources
        if isinstance(item, StepValueSource) and item.path[0] == "time_context"
    )
    if temporal_sources or "time_context" in roles:
        if (
            roles != ("time_context",) or len(temporal_sources) != 1
            or temporal_sources[0].path != ("time_context",)
        ):
            raise RecipeRegistryError(f"{where}: time_context requires the whole IR context and its declared time encoder")
        try:
            time_binding_bounds(declaration)
        except ValueError as exc:
            raise RecipeRegistryError(f"{where}: {exc}") from exc
    dependencies = {item.call_index for item in sources if isinstance(item, CallValueSource)}
    if any(
        isinstance(item, StepValueSource) and item.path == ("target", "ids")
        for item in sources
    ) and roles != ("target_id",):
        raise RecipeRegistryError(f"{where}: target identities require a target_id encoder role")
    if any(
        isinstance(item, StepValueSource) and item.path == ("query",)
        for item in sources
    ) and roles != ("query",):
        raise RecipeRegistryError(f"{where}: whole queries require a query encoder role")
    if dependencies and (roles != ("target_id",) or isinstance(source, EncoderValueSource)):
        raise RecipeRegistryError(f"{where}: candidate dependency requires a target_id parameter")
    return RecipeParameter(name, source)


def _predicate_bindings(
    raw: Any, graph: CapabilityGraph, endpoint_defs: Mapping[str, Any],
    *, broker: str, origin: str,
) -> tuple[RequestConstraintCapability, ...]:
    from alertissimo.orchestration.ir.predicates import ComparisonPredicate
    from .capability_graph import RequestConstraintCapability, canonical_semantic_path

    operators = get_args(ComparisonPredicate.model_fields["operator"].annotation)
    compiled = []
    for endpoint, bindings in sorted(_mapping(raw, "predicate_bindings").items()):
        where = f"predicate_bindings.{endpoint}"
        if endpoint not in endpoint_defs:
            raise RecipeRegistryError(f"{where}: unknown endpoint")
        spec = _mapping(endpoint_defs[endpoint], where)
        parameters = _mapping(spec.get("params", {}), where)
        filters = spec.get("server_filters", [])
        if not isinstance(filters, list) or any(not isinstance(item, str) for item in filters):
            raise RecipeRegistryError(f"{where}: invalid server_filters")
        fields = graph.fields_for_endpoint(broker, origin, endpoint)

        def qualified(path):
            record, separator, field = path.partition(".")
            if "@" in record and ":" not in record:
                record += ":" + broker
            return record + (separator + field if separator else "")

        def matches_path(mapped, requested):
            mapped, requested = qualified(mapped), qualified(requested)
            if mapped == requested:
                return True
            # A dynamic producer mapping can emit a fixed producer qualifier.
            # No other template slot or channel is relaxed by this check.
            pattern = re.escape(mapped).replace(r"\{producer\}", r"[a-z][a-z0-9_]*")
            return "{producer}" in mapped and re.fullmatch(pattern, requested) is not None

        paths = {canonical_semantic_path(item.semantic_path) for item in fields}
        paths.update(qualified(item.semantic_path) for item in fields
                     if "@" in item.semantic_record_type and "{" not in item.semantic_record_type)
        if not isinstance(bindings, list) or not bindings:
            raise RecipeRegistryError(f"{where}: bindings must be a non-empty list")
        seen_parameters, seen_constraints = set(), set()
        for index, raw_binding in enumerate(bindings):
            location = f"{where}[{index}]"
            binding = _mapping(raw_binding, location)
            _keys(binding, {"path", "operator", "parameter", "values", "exact", "sql", "elasticsearch", "params"}, {"path", "operator", "parameter"}, location)
            parameter, path, operator = binding["parameter"], binding["path"], binding["operator"]
            if not isinstance(path, str) or not (
                qualified(path) in paths or any(matches_path(item.semantic_path, path) for item in fields)
            ):
                raise RecipeRegistryError(f"{location}: path must reference an existing endpoint ontology mapping")
            canonical_path = canonical_semantic_path(path)
            mapped_fields = tuple(item for item in fields
                                  if canonical_semantic_path(item.semantic_path) == canonical_path
                                  and ("@" not in path or matches_path(item.semantic_path, path)))
            if not isinstance(operator, str) or operator not in operators:
                raise RecipeRegistryError(f"{location}: operator must be an IR comparison operator")
            if parameter is None:
                # A positively tagged population can choose an endpoint without
                # inventing a physical flag parameter. The delivered flag still
                # participates in the local assertion check.
                values = binding.get("values")
                if (len(bindings) != 1 or "@" not in path or operator != "="
                    or values != [True] or values[0] is not True or binding.get("exact") is not False
                    or {"sql", "elasticsearch", "params"} & binding.keys()):
                    raise RecipeRegistryError(
                        f"{location}: an intrinsic endpoint selector requires one qualified true equality "
                        "with a residual recheck and no physical parameter assignments"
                    )
                compiled.append(RequestConstraintCapability(
                    broker, origin, endpoint, None, path, operator, values=(True,), exact=False,
                ))
                continue
            if not isinstance(parameter, str) or parameter not in parameters:
                raise RecipeRegistryError(f"{location}: parameter must name a declared parameter")
            if parameter not in filters:
                raise RecipeRegistryError(f"{location}: parameter must be a server filter")
            declaration = _mapping(parameters[parameter], location)
            roles, adapter = _encoder(declaration, location)
            if "semantic_predicate" in roles and roles != ("semantic_predicate",):
                raise RecipeRegistryError(f"{location}: semantic_predicate must be the only encoder operand")
            if adapter == "alertissimo.data_layer.transforms.request:numeric_lower_bound" and (
                operator != ">=" or declaration.get("type") != "array"
                or roles != ("semantic_predicate",)
            ):
                raise RecipeRegistryError(f"{location}: numeric_lower_bound requires an array parameter and >= predicate binding")
            if adapter == "alertissimo.data_layer.transforms.request:object_mjd_range":
                field = declaration["binding"].get("adapter_options", {}).get("field")
                if (operator != ">=" or declaration.get("type") != "array"
                    or roles != ("time_context",) or field not in ("first", "last")
                    or canonical_path != f"summary.time.{field}_mjd"):
                    raise RecipeRegistryError(f"{location}: object_mjd_range requires a matching summary field, array parameter and >= predicate binding")
            sql_column, sql_subtract, sql_order_by = None, 0, None
            if "sql" in binding:
                sql = _mapping(binding["sql"], location)
                _keys(sql, {"column", "subtract", "order_by"}, {"column", "order_by"}, location)
                sql_column, sql_subtract, sql_order_by = sql["column"], sql.get("subtract", 0), sql["order_by"]
                if operator == "!=":
                    raise RecipeRegistryError(f"{location}: SQL != requires a separate null-semantics contract")
                if declaration.get("type") != "string" or "semantic_predicate" in roles:
                    raise RecipeRegistryError(f"{location}: SQL conditions require a physical string parameter without a literal encoder")
                if any(not isinstance(column, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", column)
                       for column in (sql_column, sql_order_by)):
                    raise RecipeRegistryError(f"{location}: SQL columns must be qualified identifiers")
                fields = graph.fields_for_endpoint(broker, origin, endpoint)
                matches = tuple(item for item in mapped_fields
                                if item.raw_field == sql_column.split(".")[1])
                identities = tuple(item for item in fields
                                   if canonical_semantic_path(item.semantic_path) == "summary.identity.object_id"
                                   and item.raw_field == sql_order_by.split(".")[1])
                if not matches or not identities:
                    raise RecipeRegistryError(f"{location}: SQL column and ordering must reference mapped output and identity")
                if type(sql_subtract) not in (int, float) or not math.isfinite(sql_subtract):
                    raise RecipeRegistryError(f"{location}: SQL subtract must be a finite number")
                transforms = tuple(item for item in graph.transform_capabilities
                                   if item.broker == broker and item.origin == origin
                                   and item.semantic_path in {field.semantic_path for field in matches}
                                   and item.raw_ref in {field.raw_ref for field in matches})
                # Admit the already implemented JD-to-MJD response arithmetic,
                # or an untransformed column. Other conversions need their own proof.
                if (sql_subtract == 2400000.5 and transforms and all(item.transform_type == "jd_to_mjd" for item in transforms)):
                    pass
                elif sql_subtract != 0 or transforms:
                    raise RecipeRegistryError(f"{location}: SQL subtraction must match the output mapping transform")
                if "values" in binding:
                    from ..transforms.sql import enum_comparison
                    try:
                        if not isinstance(binding["values"], list):
                            raise ValueError("SQL label domain must be a list")
                        enum_comparison(sql_column, operator, binding["values"][0], values=tuple(binding["values"]))
                    except (ValueError, TypeError, IndexError) as error:
                        raise RecipeRegistryError(f"{location}: SQL symbolic equality requires an admitted safe label") from error
                    if sql_subtract != 0 or binding.get("exact") is not False:
                        raise RecipeRegistryError(f"{location}: SQL symbolic equality requires no subtraction and an explicit residual recheck")
                elif binding.get("exact", True) is not True:
                    raise RecipeRegistryError(f"{location}: numeric SQL bindings require exact comparisons without a values domain")
            elasticsearch_field = None
            elasticsearch_identity = None
            if "elasticsearch" in binding:
                from ..transforms.elasticsearch import numeric_comparison

                representation = _mapping(binding["elasticsearch"], location)
                _keys(representation, {"field", "identity_field"}, {"field"}, location)
                elasticsearch_field = representation["field"]
                elasticsearch_identity = representation.get("identity_field")
                if "identity_field" in representation and elasticsearch_identity is None:
                    raise RecipeRegistryError(f"{location}: Elasticsearch identity field must be a mapped object identity")
                try:
                    numeric_comparison(elasticsearch_field, operator, 0, identity_field=elasticsearch_identity)
                except ValueError as error:
                    raise RecipeRegistryError(f"{location}: {error}") from error
                if ("sql" in binding or declaration.get("type") != "dict" or roles or adapter is not None
                    or binding.get("exact", True) is not True or "values" in binding):
                    raise RecipeRegistryError(f"{location}: Elasticsearch requires a dict filter, exact numeric comparisons and no other encoder")
                elasticsearch_fields = tuple(item for item in mapped_fields
                                             if item.raw_field == elasticsearch_field)
                if not elasticsearch_fields:
                    raise RecipeRegistryError(f"{location}: Elasticsearch field must match the endpoint output mapping")
                if elasticsearch_identity is not None and not any(
                    canonical_semantic_path(item.semantic_path) == "summary.identity.object_id"
                    and item.raw_field in {elasticsearch_identity, elasticsearch_identity + ".0"}
                    for item in graph.fields_for_endpoint(broker, origin, endpoint)
                ):
                    raise RecipeRegistryError(f"{location}: Elasticsearch identity field must be a mapped object identity")
                if any(item.broker == broker and item.origin == origin
                       and item.semantic_path in {field.semantic_path for field in elasticsearch_fields}
                       and item.raw_ref in {field.raw_ref for field in elasticsearch_fields}
                       for item in graph.transform_capabilities):
                    raise RecipeRegistryError(f"{location}: Elasticsearch numeric bindings require untransformed output fields")
            exact = binding.get("exact", True)
            if type(exact) is not bool:
                raise RecipeRegistryError(f"{location}: exact must be boolean")
            values = None
            if "values" in binding:
                raw_values = binding["values"]
                if not isinstance(raw_values, list) or not raw_values or any(
                    type(value) not in (str, int, float, bool) for value in raw_values
                ):
                    raise RecipeRegistryError(f"{location}: values must be a non-empty list of scalar literals")
                values = tuple(
                    _constant(value, _mapping(parameters[parameter], location), location).value
                    for value in raw_values
                )
            assignments = []
            for name, raw_assignment in sorted(_mapping(binding.get("params", {}), location + ".params").items()):
                if name not in parameters:
                    raise RecipeRegistryError(f"{location}.params: unknown parameter {name!r}")
                if name == parameter:
                    raise RecipeRegistryError(f"{location}.params: cannot repeat the binding parameter {name!r}")
                assignment = _mapping(raw_assignment, location + ".params." + name)
                _keys(assignment, {"value"}, {"value"}, location + ".params." + name)
                constant = _constant(assignment["value"], _mapping(parameters[name], location), location + ".params." + name)
                assignments.append(RecipeParameter(name, constant))
            key = (path, operator)
            previous = tuple(item for item in compiled if item.endpoint == endpoint and item.parameter == parameter)
            same_representation = (
                sql_column is not None and all(item.sql_column is not None and item.sql_order_by == sql_order_by for item in previous)
                or elasticsearch_field is not None and all(item.elasticsearch_field is not None
                    and item.elasticsearch_identity == elasticsearch_identity for item in previous)
            )
            # Distinct producer-qualified forms may encode the same physical
            # parameter. The realizer selects the specific form, or the generic
            # fallback; repeated same-path declarations remain invalid.
            producer_forms = all(
                canonical_semantic_path(item.semantic_path) == canonical_path
                and item.operator == operator
                and item.sql_column is None and item.elasticsearch_field is None
                and ("@" in path or "@" in item.semantic_path)
                for item in previous
            ) and sql_column is None and elasticsearch_field is None
            if key in seen_constraints or parameter in seen_parameters and not (same_representation or producer_forms):
                raise RecipeRegistryError(f"{location}: duplicate parameter or path/operator binding")
            seen_parameters.add(parameter)
            seen_constraints.add(key)
            compiled.append(RequestConstraintCapability(
                broker, origin, endpoint, parameter, path, operator, values, exact,
                sql_column, sql_subtract, sql_order_by,
                elasticsearch_field,
                elasticsearch_identity,
                tuple(assignments),
            ))
    return tuple(compiled)


def _latest_selections(
    raw: Any, graph: CapabilityGraph, endpoint_defs: Mapping[str, Any],
    *, broker: str, origin: str, defaults: Mapping[str, Any],
    predicates: tuple[RequestConstraintCapability, ...],
) -> tuple[LatestSelectionCapability, ...]:
    from .capability_graph import canonical_semantic_path

    compiled = []
    for endpoint, raw_selectors in sorted(_mapping(raw, "selection_bindings").items()):
        where = f"selection_bindings.{endpoint}"
        if endpoint not in endpoint_defs:
            raise RecipeRegistryError(f"{where}: unknown endpoint")
        selectors = _mapping(raw_selectors, where)
        _keys(selectors, {"latest"}, {"latest"}, where)
        latest = _mapping(selectors["latest"], where)
        _keys(latest, {"path", "params", "order", "time_scale"}, {"path", "params"}, where)
        if "order" in latest and latest["order"] != "newest_first":
            raise RecipeRegistryError(f"{where}: latest order must be newest_first")
        scale = latest.get("time_scale", "utc")
        if not isinstance(scale, str) or scale not in {"utc", "tai"}:
            raise RecipeRegistryError(f"{where}: time_scale must be utc or tai")
        path = latest["path"]
        if path != "summary.time.last_mjd":
            raise RecipeRegistryError(f"{where}: latest requires summary.time.last_mjd")
        fields = tuple(
            item for item in graph.fields_for_endpoint(broker, origin, endpoint)
            if canonical_semantic_path(item.semantic_path) == path
        )
        if not fields:
            raise RecipeRegistryError(f"{where}: selection path has no endpoint mapping")
        if not any(
            canonical_semantic_path(item.semantic_path) == "summary.identity.object_id"
            for item in graph.fields_for_endpoint(broker, origin, endpoint)
        ):
            raise RecipeRegistryError(f"{where}: selection requires a mapped object identity")
        spec = _mapping(endpoint_defs[endpoint], where)
        declarations = _mapping(spec.get("params", {}), where)
        # These are the executor's two existing exhaustive pagination contracts.
        offset_scan = all(_mapping(declarations.get(name, {}), where).get("role") == "pagination"
                          for name in ("offset", "limit")) and "page" not in declarations
        if not offset_scan and any(
            _mapping(declarations.get(name, {}), where).get("role") != "pagination"
            for name in ("page", "page_size")
        ):
            raise RecipeRegistryError(f"{where}: latest requires exhaustive page/page_size pagination")
        if any(
            declaration.get("role") == "output_format" and declaration.get("default") != "json"
            for declaration in declarations.values() if isinstance(declaration, dict)
        ):
            raise RecipeRegistryError(f"{where}: latest requires a mapped JSON response mode")
        output = _mapping(spec.get("output", {}), where)
        items = _mapping(output.get("fields", {}), where).get("items", {})
        if output.get("type") != "array" and not (
            output.get("type") == "object" and isinstance(items, dict) and items.get("type") == "array"
        ):
            raise RecipeRegistryError(f"{where}: latest requires an array or items-array response")
        transport = _mapping(spec.get("transport", {}), where)
        fixed = {
            **_mapping(defaults.get("fixed_params", {}), where),
            **_mapping(transport.get("fixed_params", {}), where),
        }
        if "page" in fixed or "offset" in fixed or fixed.get("count") or _mapping(declarations.get("count", {}), where).get("default"):
            raise RecipeRegistryError(f"{where}: latest cannot select one page or a count-only response")
        assignments = []
        for name, raw_assignment in sorted(_mapping(latest["params"], where).items()):
            declaration = _mapping(declarations.get(name, {}), where)
            if declaration.get("role") != "ordering" or name not in spec.get("server_filters", []):
                raise RecipeRegistryError(f"{where}: selection parameters must be ordering server filters")
            assignment = _mapping(raw_assignment, where)
            _keys(assignment, {"value"}, {"value"}, where)
            constant = _constant(assignment["value"], declaration, where)
            if name in fixed and fixed[name] != constant.value:
                raise RecipeRegistryError(f"{where}: selection conflicts with a fixed parameter")
            assignments.append(RecipeParameter(name, constant))
        values = [item.source.value for item in assignments]
        raw_fields = {item.raw_field for item in fields}
        if offset_scan:
            # SQL discovery already compiles a mapped identity ORDER BY and a
            # constant projection. Exhaust it in that stable order, then rank
            # the whole normalized population locally; never inject top-N SQL.
            sql = tuple(item for item in predicates if item.endpoint == endpoint and item.sql_column is not None)
            offset_default = declarations["offset"].get("default", 0)
            if (assignments or output.get("type") != "array" or not sql
                or len({item.sql_order_by for item in sql}) != 1
                or type(offset_default) is not int or offset_default != 0):
                raise RecipeRegistryError(f"{where}: offset latest requires mapped SQL identity ordering and empty params")
        elif len(values) != 2 or "DESC" not in values or not any(value in raw_fields for value in values if isinstance(value, str)):
            raise RecipeRegistryError(f"{where}: latest requires the mapped raw ordering field and DESC")
        compiled.append(LatestSelectionCapability(broker, origin, endpoint, path, tuple(assignments),
                                                  order=latest.get("order"), time_scale=scale))
    return tuple(compiled)



def _material_latest(raw: Any, calls: list[RecipeCall], endpoint_defs: Mapping[str, Any], graph: CapabilityGraph, where: str,
                     selections=()) -> LatestSelectionCapability:
    """Compile complete discovery plus required summary or detection recency."""
    from .capability_graph import canonical_semantic_path
    proof = _mapping(raw, where)
    _keys(proof, {"call", "complete", "history"}, {"call", "complete"}, where)
    index = proof["call"]
    if proof["complete"] is not True or type(index) is not int or not 0 <= index < len(calls):
        raise RecipeRegistryError(f"{where}: latest evidence requires a complete finite discovery or evidence call")
    root, evidence = calls[0], calls[index]
    if not root.required or not evidence.required:
        raise RecipeRegistryError(f"{where}: latest discovery and summary must be required")
    root_spec, spec = endpoint_defs[root.endpoint], endpoint_defs[evidence.endpoint]
    if any(p.get("role") in {"pagination", "result_limit"} for p in root_spec.get("params", {}).values()):
        raise RecipeRegistryError(f"{where}: material latest requires an uncapped finite discovery contract")
    if index == 0:
        if ("history" in proof or root_spec.get("output", {}).get("type") != "array"
                or not (root_spec.get("transport") or {}).get("kind") == "python_client"):
            raise RecipeRegistryError(f"{where}: same-call latest requires a complete client summary array")
        def field(path):
            fields = tuple(f for f in root.outputs
                           if canonical_semantic_path(f.semantic_path) == path and f.payload_path == "[]"
                           and f.semantic_record_type == f"summary@{f.origin}:{f.broker}")
            if len(fields) != 1:
                raise RecipeRegistryError(f"{where}: missing unique latest field {path}")
            return fields[0]

        identity = field("summary.identity.object_id")
        recency = field("summary.time.last_mjd")
        return LatestSelectionCapability(identity.broker, identity.origin, root.endpoint,
                                         "summary.time.last_mjd", (), 0,
                                         identity.raw_field, identity.raw_field, recency.raw_field)
    if "history" in proof:
        history = _mapping(proof["history"], f"{where}.history")
        _keys(history, {"payload", "time_scale", "detection_identity"},
              {"payload", "time_scale", "detection_identity"}, f"{where}.history")
        # The pinned native iterator exhausts discovery. Histories must be
        # singular, identity-checked and unfiltered; no top-N enters either call.
        if root_spec.get("method") != "python" or root_spec.get("output", {}).get("type") != "iterator":
            raise RecipeRegistryError(f"{where}: history latest requires complete native iterator discovery")
        root_inputs = tuple(value for parameter in root.params
                            for value in (tuple(source for _, source in parameter.source.inputs)
                                          if isinstance(parameter.source, EncoderValueSource) else (parameter.source,)))
        complete_cone = (root_inputs and all(isinstance(value, StepValueSource) for value in root_inputs)
                         and {value.path for value in root_inputs} == {("ra",), ("dec",), ("radius",)})
        if not complete_cone and (not root.predicate_bindings or any(
            item.elasticsearch_identity is None for item in root.predicate_bindings)):
            raise RecipeRegistryError(f"{where}: history latest requires identity-scoped discovery predicates or a complete cone")
        if (len(evidence.params) != 1 or not isinstance(evidence.params[0].source, CallValueSource)
            or evidence.params[0].source.call_index != 0
            or evidence.params[0].source.semantic_path != "summary.identity.object_id"
            or set(spec.get("params", {})) != {evidence.params[0].parameter}
            or any(p.get("role") in {"pagination", "result_limit"} for p in spec.get("params", {}).values())):
            raise RecipeRegistryError(f"{where}: history latest requires unfiltered identity-bound history")
        temporal = _time_selection({**history, "mode": "last", "method": "material", "call": index,
                                    "complete": True, "reduction": "max"}, calls, endpoint_defs, graph, where)
        if temporal.response_identity is None or temporal.target_collection is not None:
            raise RecipeRegistryError(f"{where}: history latest requires singular response identity coverage")
        identities = {(f.broker, f.origin) for f in root.outputs
                      if canonical_semantic_path(f.semantic_path) == "summary.identity.object_id"}
        if len(identities) != 1:
            raise RecipeRegistryError(f"{where}: history latest requires one discovery identity namespace")
        broker, origin = identities.pop()
        root_ids = [f for f in root.outputs if canonical_semantic_path(f.semantic_path) == "summary.identity.object_id"]
        partitions = [p for p in graph.payload_capabilities if p.broker == broker and p.origin == origin
                      and p.endpoint == root.endpoint and p.payload_key == root_ids[0].payload_key]
        if len(root_ids) != 1 or len(partitions) != 1 or partitions[0].partition_mode != "field" or partitions[0].path != "[]":
            raise RecipeRegistryError(f"{where}: history latest requires one mapped discovery partition")
        partition_fields = [f for f in root.outputs if f.payload_key == root_ids[0].payload_key
                            and f.raw_field == partitions[0].partition_field]
        evidence_fields = [f for f in evidence.outputs if f.payload_path == "." and len(partition_fields) == 1
                           and f.semantic_path == partition_fields[0].semantic_path]
        if len(partition_fields) != 1 or len(evidence_fields) != 1:
            raise RecipeRegistryError(f"{where}: history latest requires mapped matching response partitions")
        return LatestSelectionCapability(
            broker, origin, root.endpoint, "measurement.time.mjd", (), index,
            discovery_identity=root_ids[0].raw_field, evidence_identity=temporal.response_identity,
            history=temporal, discovery_partition=partition_fields[0].raw_field,
            evidence_partition=evidence_fields[0].raw_field,
        )
    if root_spec.get("output", {}).get("type") not in {"array", "object"} or spec.get("output", {}).get("type") != "array":
        raise RecipeRegistryError(f"{where}: material latest requires a mapped discovery collection and summary array")
    targets = [p for p in evidence.params if isinstance(p.source, CallValueSource)]
    if len(targets) != 1 or targets[0].source.call_index != 0:
        raise RecipeRegistryError(f"{where}: latest summary must consume discovery identities")
    limit = spec["params"][targets[0].parameter].get("binding", {}).get("max_items")
    constants = {p.parameter: p.source.value for p in evidence.params if isinstance(p.source, ConstantValueSource)}
    if type(limit) is not int or limit <= 0 or type(constants.get("limit")) is not int or constants["limit"] < limit or constants.get("offset") != 0:
        raise RecipeRegistryError(f"{where}: latest summary needs a bounded identity batch and a covering limit with offset zero")
    projection = constants.get(spec.get("projection", {}).get("param"))
    if not isinstance(projection, str):
        raise RecipeRegistryError(f"{where}: latest summary requires a constant projection")
    columns = {c.strip().split(".")[-1] for c in projection.split(",")}
    def field(call, path, projected=False):
        fields = [f for f in call.outputs if canonical_semantic_path(f.semantic_path) == path
                  and f.semantic_record_type == f"summary@{f.origin}:{f.broker}"
                  and (f.payload_path == "[]" if projected else f.payload_path.endswith("[]"))
                  and (not projected or f.raw_field in columns)]
        if len(fields) != 1:
            raise RecipeRegistryError(f"{where}: latest requires one projected identity/recency field per response")
        return fields[0]
    identity = field(root, "summary.identity.object_id")
    summary_id = field(evidence, "summary.identity.object_id", True)
    recency = field(evidence, "summary.time.last_mjd", True)
    selection = next((item for item in selections if item.endpoint == evidence.endpoint), None)
    return LatestSelectionCapability(identity.broker, identity.origin, root.endpoint, "summary.time.last_mjd", (),
                                     index, identity.raw_field, summary_id.raw_field, recency.raw_field,
                                     time_scale=selection.time_scale if selection is not None else "utc")


def _time_selection(
    raw: Any, calls: list[RecipeCall], endpoint_defs: Mapping[str, Any],
    graph: CapabilityGraph, where: str, *, target_kind: str | None = None,
) -> TimeSelectionCapability:
    """Compile evidence in the existing recipe; mapping possibility is not coverage."""
    from .capability_graph import canonical_semantic_path

    proof = _mapping(raw, where)
    _keys(proof, {"mode", "method", "call", "payload", "complete", "time_scale", "detection_identity", "reduction"},
          {"mode", "method", "call", "payload", "complete", "time_scale"}, where)
    mode, method, index = proof["mode"], proof["method"], proof["call"]
    if not isinstance(mode, str) or mode not in {"detection", "first", "last"}:
        raise RecipeRegistryError(f"{where}: invalid time selection mode")
    if not isinstance(method, str) or method not in {"native", "material"}:
        raise RecipeRegistryError(f"{where}: method must be native or material")
    if type(index) is not int or not 0 <= index < len(calls) or not calls[index].required:
        raise RecipeRegistryError(f"{where}: evidence call must be an existing required call")
    if (type(proof["complete"]) is not bool or not isinstance(proof["time_scale"], str)
        or proof["time_scale"] not in {"utc", "tai"}):
        raise RecipeRegistryError(f"{where}: complete must be boolean and time_scale must be utc or tai")
    payload = proof["payload"]
    if not isinstance(payload, str):
        raise RecipeRegistryError(f"{where}: payload must identify mapped time evidence")
    reduction = proof.get("reduction")
    if "reduction" in proof and (
        (mode, reduction) not in (("first", "min"), ("last", "max"))
        or method != "material" or index == 0 or not proof["complete"]
        or proof.get("detection_identity") != "measurement.identity.source_id"
    ):
        raise RecipeRegistryError(f"{where}: reduction requires complete material detection history, source identity and matching first/min or last/max")
    path = "measurement.time.mjd" if mode == "detection" or reduction else f"summary.time.{mode}_mjd"
    noun = "measurement" if mode == "detection" or reduction else "summary"
    fields = tuple(item for item in calls[index].outputs if item.payload_key == payload
                   and item.semantic_record_type == f"{noun}@{item.origin}:{item.broker}")
    spec = endpoint_defs[calls[index].endpoint]
    projection = spec.get("projection") or {}
    parameter = projection.get("param")
    if projection.get("supports_columns") and parameter is not None:
        assignment = next((item for item in calls[index].params if item.parameter == parameter), None)
        if assignment is not None:
            if not isinstance(assignment.source, ConstantValueSource) or not isinstance(assignment.source.value, str):
                raise RecipeRegistryError(f"{where}: temporal evidence needs a constant verified projection")
            columns = {column.strip().split(".")[-1] for column in assignment.source.value.split(",")}
            fields = tuple(item for item in fields if item.raw_field in columns)
    if not any(canonical_semantic_path(item.semantic_path) == path for item in fields):
        raise RecipeRegistryError(f"{where}: payload must identify mapped time evidence for {path}")
    detection_identity = proof.get("detection_identity")
    if "detection_identity" in proof and (
        noun != "measurement" or detection_identity != "measurement.identity.source_id"
        or not any(canonical_semantic_path(item.semantic_path) == detection_identity for item in fields)
    ):
        raise RecipeRegistryError(f"{where}: detection_identity requires a mapped source identity in the detection evidence payload")
    if noun == "measurement" and target_kind != "event" and not any(
        canonical_semantic_path(item.semantic_path).startswith("measurement.photometry.")
        and item.relative_field_path.endswith((".mag", ".flux"))
        and "limit" not in item.relative_field_path.split(".") for item in fields
    ):
        raise RecipeRegistryError(f"{where}: detection evidence must map ordinary photometry in the same payload")
    if index and {item.source.call_index for item in calls[index].params
                  if isinstance(item.source, CallValueSource)} != {0}:
        raise RecipeRegistryError(f"{where}: evidence call must consume discovery identities")
    encoded = []
    encoded_scales = set()
    for item in calls[0].params:
        source = item.source
        sources = tuple(value for _, value in source.inputs) if isinstance(source, EncoderValueSource) else (source,)
        if any(isinstance(value, StepValueSource) and value.path == ("time_context",) for value in sources):
            declaration = endpoint_defs[calls[0].endpoint]["params"][item.parameter]
            try:
                encoded.extend(time_binding_bounds(declaration, mode=mode))
                encoded_scales.add(time_context_declaration(declaration).get("binding", {}).get("adapter_options", {}).get("time_scale", "utc"))
            except ValueError as exc:
                raise RecipeRegistryError(f"{where}: {exc}") from exc
    if method == "native" and encoded_scales and encoded_scales != {proof["time_scale"]}:
        raise RecipeRegistryError(f"{where}: native time proof and request encoder time_scale must agree")
    if method == "native" and (index != 0 or not proof["complete"] or not encoded):
        raise RecipeRegistryError(f"{where}: native selection requires complete discovery-call evidence and encoded bounds")
    paths = {item.payload_path for item in fields}
    if len(paths) != 1:
        raise RecipeRegistryError(f"{where}: temporal evidence must have one payload path")
    discovery_paths = {item.payload_path for item in calls[0].outputs
                       if canonical_semantic_path(item.semantic_path) == "summary.identity.object_id"}
    if len(discovery_paths) != 1:
        raise RecipeRegistryError(f"{where}: temporal discovery requires one mapped identity payload")
    required_paths = []
    for call_index, call in enumerate(calls):
        if not call.required:
            continue
        identities = {item.payload_path for item in call.outputs
                      if canonical_semantic_path(item.semantic_path) == "summary.identity.object_id"}
        if "." in identities:
            # A full object envelope may also carry historical summary snapshots
            # inside alerts. The response envelope owns request identity coverage.
            identities = {"."}
        if len(identities) > 1:
            raise RecipeRegistryError(f"{where}: required temporal call has ambiguous identity payloads")
        if identities:
            required_paths.append((call_index, identities.pop()))
    payload_spec, = (item for item in graph.payload_capabilities
                     if item.broker == fields[0].broker and item.origin == fields[0].origin
                     and item.endpoint == calls[index].endpoint and item.payload_key == payload)
    if payload_spec.partition_mode not in {"single", "field", "root_field"}:
        raise RecipeRegistryError(f"{where}: temporal evidence requires an object partition")
    response_identity = target_parameter = target_collection = None
    if payload_spec.partition_mode == "root_field":
        response_identity = payload_spec.partition_field
        targets = [item for item in calls[index].params if isinstance(item.source, CallValueSource)]
        if not response_identity or not payload_spec.path.startswith("[].") or len(targets) != 1:
            raise RecipeRegistryError(f"{where}: batched temporal evidence needs a root identity and one target binding")
        target_parameter = targets[0].parameter
        declaration = spec["params"][target_parameter]
        target_collection = declaration.get("binding", {}).get("collection")
        if target_collection not in (None, "csv") or declaration.get("binding", {}).get("adapter") is not None:
            raise RecipeRegistryError(f"{where}: batched temporal evidence requires direct singular or CSV target encoding")
    elif index and detection_identity is not None and payload_spec.partition_mode == "single" and spec.get("output", {}).get("type") in {"object", "object_or_null"}:
        targets = [item for item in calls[index].params if isinstance(item.source, CallValueSource)]
        identities = [item for item in calls[index].outputs
                      if canonical_semantic_path(item.semantic_path) == "summary.identity.object_id"
                      and item.payload_path == "."]
        if len(identities) > 1:
            # A singular envelope can repeat its identity inside summaries.
            # Prefer its declared top-level key, independent of row contents.
            identities = [item for item in identities if "." not in item.raw_field]
        if len(targets) != 1 or len(identities) != 1:
            raise RecipeRegistryError(f"{where}: single-object temporal evidence requires one mapped root identity and target")
        declaration = spec["params"][targets[0].parameter]
        if declaration.get("binding", {}).get("collection") is not None or declaration.get("binding", {}).get("adapter") is not None:
            raise RecipeRegistryError(f"{where}: single-object temporal evidence requires singular target encoding")
        response_identity, target_parameter = identities[0].raw_field, targets[0].parameter
    return TimeSelectionCapability(
        mode, method, index, payload, proof["complete"], proof["time_scale"], paths.pop(), tuple(required_paths),
        response_identity, target_parameter, target_collection, detection_identity, reduction,
    )


def _delivered_bands(document, graph, endpoint_defs, *, broker, origin):
    """Validate the approved endpoint/qualified-collection delivery declaration."""
    from alertissimo.data_layer.semantic_model import SemanticPathModel

    document = _mapping(document, "delivered_bands")
    if not document:
        return {}
    model = SemanticPathModel.from_ontology()
    result = {}
    for endpoint, raw in _mapping(document, "delivered_bands").items():
        if endpoint not in endpoint_defs:
            raise RecipeRegistryError(f"delivered_bands: unknown endpoint {endpoint!r}")
        collections = _mapping(raw, f"delivered_bands.{endpoint}")
        if not collections:
            raise RecipeRegistryError("delivered_bands: collection declarations must be non-empty")
        entries = []
        for path, bands in collections.items():
            if (not path.startswith(f"lightcurve@{origin}:{broker}.")
                or path not in model.array_boundaries(path)
                or not any(field.semantic_path.startswith(path + ".")
                           for field in graph.fields_for_endpoint(broker, origin, endpoint))):
                raise RecipeRegistryError(f"delivered_bands: endpoint does not produce collection {path!r}")
            domain = (model.parameter_domain(path + ".photometry.{band}", origin)
                      or model.parameter_domain(path + ".forced_photometry.{band}", origin))
            if (not isinstance(bands, list) or not bands
                or any(not isinstance(band, str) for band in bands)
                or len(set(bands)) != len(bands) or domain is None or not set(bands) <= set(domain)):
                raise RecipeRegistryError(f"delivered_bands: bands must be non-empty, unique members of {domain!r}")
            entries.append((path, tuple(bands)))
        result[endpoint] = tuple(entries)
    return result


def load_provider_capabilities(
    path: Path, graph: CapabilityGraph, endpoint_defs: Mapping[str, Any],
    *, broker: str, origin: str,
    transport_defaults: Mapping[str, Any] | None = None,
) -> ProviderCapabilities:
    """Compile recipes and endpoint predicate translations from one declaration."""
    try:
        with path.open(encoding="utf-8") as stream:
            document = _mapping(safe_load_yaml(stream), str(path))
        _keys(
            document, {"broker", "origin", "description", "recipes", "predicate_bindings", "selection_bindings", "delivered_bands"},
            {"broker", "origin", "recipes"}, str(path),
        )
        if document["broker"] != broker or document["origin"] != origin:
            raise RecipeRegistryError("broker/origin do not match provider contracts")
        if "description" in document and not isinstance(document["description"], str):
            raise RecipeRegistryError("description must be a string")
        recipes = _mapping(document["recipes"], "recipes")
        delivery = _delivered_bands(document.get("delivered_bands", {}), graph, endpoint_defs,
                                    broker=broker, origin=origin)
        predicates = _predicate_bindings(
            document.get("predicate_bindings", {}), graph, endpoint_defs,
            broker=broker, origin=origin,
        )
        defaults = _mapping(transport_defaults or {}, "transport_defaults")
        selections = _latest_selections(
            document.get("selection_bindings", {}), graph, endpoint_defs,
            broker=broker, origin=origin, defaults=defaults, predicates=predicates,
        )
        if any(
            binding.endpoint == selection.endpoint
            and binding.parameter in {item.parameter for item in selection.params}
            for binding in predicates for selection in selections
        ):
            raise RecipeRegistryError("selection parameters conflict with predicate bindings")
        models = _step_models()
        compiled = []
        for op, alternatives in sorted(recipes.items()):
            if op not in models:
                raise RecipeRegistryError(f"unknown IR operation {op!r}")
            if not isinstance(alternatives, list) or not alternatives:
                raise RecipeRegistryError(f"recipes.{op}: alternatives must be a non-empty list")
            for alternative_index, raw_recipe in enumerate(alternatives):
                where = f"recipes.{op}[{alternative_index}]"
                recipe = _mapping(raw_recipe, where)
                targeted = op in {"lookup", "get_cutout", "get_data_product", "get_summary"}
                required_keys = {"calls", "target_kind"} if targeted else {"calls"}
                keys = required_keys | ({"time_selection", "latest_selection"} if op in {"cone_search", "semantic_search", "sql_query"} else set())
                if op == "semantic_search":
                    keys.add("target_kind")
                _keys(recipe, keys, required_keys, where)
                raw_temporal = _mapping(recipe["time_selection"], where) if "time_selection" in recipe else {}
                target_kind = None
                if targeted:
                    try:
                        targeted_step = models[op](target={
                            "ids": ["recipe-validation"], "kind": recipe["target_kind"],
                        })
                    except ValidationError as exc:
                        raise RecipeRegistryError(
                            f"{where}: target_kind must be a valid {models[op].__name__} target kind"
                        ) from exc
                    target_kind = targeted_step.target.kind
                    if target_kind is None:
                        raise RecipeRegistryError(
                            f"{where}: target_kind must be an explicit {models[op].__name__} target kind"
                        )
                elif "target_kind" in recipe:
                    target_kind = recipe["target_kind"]
                    if target_kind not in ("object", "event"):
                        raise RecipeRegistryError(f"{where}: semantic search target_kind must be 'object' or 'event'")
                raw_calls = recipe["calls"]
                if not isinstance(raw_calls, list) or not raw_calls:
                    raise RecipeRegistryError(f"{where}: calls must be a non-empty list")
                calls: list[RecipeCall] = []
                for index, raw_call in enumerate(raw_calls):
                    call_where = f"{where}.calls[{index}]"
                    call = _mapping(raw_call, call_where)
                    _keys(
                        call, {"endpoint", "required", "params", "sql_join"},
                        {"endpoint"}, call_where,
                    )
                    endpoint, required = call["endpoint"], call.get("required", True)
                    if not isinstance(endpoint, str) or endpoint not in endpoint_defs:
                        raise RecipeRegistryError(f"{call_where}: unknown endpoint {endpoint!r}")
                    if type(required) is not bool:
                        raise RecipeRegistryError(f"{call_where}: required must be boolean")
                    spec = _mapping(endpoint_defs[endpoint], call_where)
                    declarations = _mapping(spec.get("params", {}), call_where)
                    params = _mapping(call.get("params", {}), call_where)
                    transport = _mapping(spec.get("transport", {}), call_where)
                    fixed = {
                        **_mapping(defaults.get("fixed_params", {}), call_where),
                        **_mapping(transport.get("fixed_params", {}), call_where),
                    }
                    assignments = []
                    dependencies = set()
                    for name, raw in params.items():
                        if name not in declarations:
                            raise RecipeRegistryError(f"{call_where}: unknown parameter {name!r}")
                        if name in fixed and (
                            not isinstance(raw, dict) or set(raw) != {"value"}
                            or raw["value"] != fixed[name]
                        ):
                            raise RecipeRegistryError(f"{call_where}: assignment conflicts with fixed parameter {name!r}")
                        assignment = _parameter(
                            name, raw, _mapping(declarations[name], call_where),
                            models[op], calls, f"{call_where}.params.{name}",
                        )
                        assignments.append(assignment)
                        if isinstance(assignment.source, CallValueSource):
                            dependencies.add(assignment.source.call_index)
                    if len(dependencies) > 1:
                        raise RecipeRegistryError(f"{call_where}: only one candidate owner is supported")
                    if required and any(not calls[owner].required for owner in dependencies):
                        raise RecipeRegistryError(f"{call_where}: required call depends on an optional call")
                    if index == 0 and op in {"cone_search", "semantic_search", "sql_query"}:
                        bounds = set()
                        padded = False
                        for assignment in assignments:
                            if isinstance(assignment.source, ConstantValueSource):
                                continue
                            source = assignment.source
                            sources = (tuple(value for _, value in source.inputs)
                                       if isinstance(source, EncoderValueSource) else (source,))
                            if any(isinstance(value, StepValueSource) and value.path == ("time_context",)
                                   for value in sources):
                                proof_mode = raw_temporal.get("mode", "detection")
                                try:
                                    bounds.update(time_binding_bounds(declarations[assignment.parameter], mode=proof_mode))
                                    options = time_context_declaration(declarations[assignment.parameter]).get("binding", {}).get("adapter_options", {})
                                    padded = padded or bool(options.get("padding_seconds", 0)) or options.get("encoding") == "utc_date"
                                except ValueError as exc:
                                    raise RecipeRegistryError(f"{call_where}: {exc}") from exc
                        if padded and not raw_temporal:
                            raise RecipeRegistryError(f"{call_where}: padded discovery bounds require time_selection evidence")
                        material_detection = (
                            raw_temporal.get("mode") == "detection"
                            and raw_temporal.get("method") == "material"
                        )
                        if bounds and bounds != {"start", "end"} and not material_detection:
                            raise RecipeRegistryError(f"{call_where}: discovery time_context must encode both start and end")
                    call_bindings = tuple(
                        item for item in predicates if item.endpoint == endpoint
                    ) if index == 0 and required and op in {"cone_search", "semantic_search", "sql_query"} else ()
                    sql_join = None
                    if "sql_join" in call:
                        join = _mapping(call["sql_join"], call_where)
                        _keys(join, {"left", "right", "right_unique"}, {"left", "right", "right_unique"}, call_where)
                        left, right = join["left"], join["right"]
                        if (not call_bindings or join["right_unique"] is not True
                            or any(not isinstance(column, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", column)
                                   for column in (left, right))
                            or left.split(".")[0] == right.split(".")[0]
                            or left.split(".")[1] != right.split(".")[1]
                            or not all(item.sql_order_by == left for item in call_bindings)
                            or len({item.parameter for item in call_bindings}) != 1
                            or not all(declarations[item.parameter].get("required") for item in call_bindings)
                            or not any(item.sql_column and item.sql_column.split(".")[0] == right.split(".")[0]
                                       for item in call_bindings)):
                            raise RecipeRegistryError(f"{call_where}: SQL join requires mapped identity ordering and a unique matching object key")
                        sql_join = SqlJoinCapability(left, right)
                    else:
                        # A bound column on another table is usable only by a
                        # call explicitly declaring its identity join. Ordinary
                        # summary searches keep their original object population.
                        call_bindings = tuple(item for item in call_bindings
                                              if item.sql_column is None
                                              or item.sql_column.split(".")[0] == item.sql_order_by.split(".")[0])
                    composable_ranges = {
                        assignment.parameter for assignment in assignments
                        if isinstance(assignment.source, StepValueSource)
                        and assignment.source.path == ("time_context",)
                        and declarations[assignment.parameter].get("binding", {}).get("adapter")
                        == "alertissimo.data_layer.transforms.request:object_mjd_range"
                    }
                    composable_sql = {
                        assignment.parameter for assignment in assignments
                        if isinstance(assignment.source, StepValueSource)
                        and assignment.source.path == ("time_context",)
                        and time_context_declaration(declarations[assignment.parameter]).get("binding", {}).get("adapter")
                        == "alertissimo.data_layer.transforms.sql:time_window_condition"
                    }
                    if any(item.parameter in params and item.parameter not in (composable_ranges | composable_sql)
                           or item.parameter in fixed for item in call_bindings):
                        raise RecipeRegistryError(f"{call_where}: predicate binding conflicts with a parameter assignment/fixed value")
                    sql_bindings = tuple(item for item in call_bindings if item.sql_column is not None)
                    for name in composable_sql:
                        options = time_context_declaration(declarations[name])["binding"]["adapter_options"]
                        time_columns = (("first_mjd", options.get("first_column")), ("last_mjd", options["last_column"]))
                        for field, column in time_columns:
                            if column is None:
                                continue
                            for operator in (">=", "<="):
                                if not any(item.parameter == name and item.semantic_path == f"summary.time.{field}"
                                           and item.operator == operator and item.sql_column == column
                                           and item.sql_subtract == options["subtract"]
                                           and item.sql_order_by == options["order_by"]
                                           for item in sql_bindings):
                                    raise RecipeRegistryError(f"{call_where}: SQL time columns, subtraction and ordering require matching mapped predicate bindings")
                    if sql_bindings:
                        constants = {item.parameter: item.source.value for item in assignments
                                     if isinstance(item.source, ConstantValueSource)}
                        projection = spec.get("projection") or {}
                        selected = constants.get(projection.get("param"))
                        columns = {item.sql_column for item in sql_bindings} | {item.sql_order_by for item in sql_bindings}
                        tables = {column.split(".")[0] for column in columns}
                        declared_tables = constants.get("tables")
                        if (not projection.get("supports_columns") or not isinstance(selected, str)
                            or not columns.issubset({column.strip() for column in selected.split(",")})
                            or (sql_join is None and (len(tables) != 1 or declared_tables not in tables))
                            or (sql_join is not None and (tables != {sql_join.left.split(".")[0], sql_join.right.split(".")[0]}
                                or not isinstance(declared_tables, str)
                                or declared_tables.split(",") != [sql_join.left.split(".")[0], sql_join.right.split(".")[0]]))):
                            raise RecipeRegistryError(f"{call_where}: SQL discovery requires a constant mapped projection and one declared table")
                        if ("offset" in params or "offset" in fixed
                            or declarations.get("offset", {}).get("role") != "pagination"
                            or declarations.get("limit", {}).get("role") != "pagination"):
                            raise RecipeRegistryError(f"{call_where}: SQL discovery requires automatic limit/offset pagination")
                    latest_selection = next((
                        item for item in selections if item.endpoint == endpoint
                    ), None) if index == 0 and required and op in {"cone_search", "semantic_search", "sql_query"} else None
                    if latest_selection is not None and any(
                        item.parameter in params for item in latest_selection.params
                    ):
                        raise RecipeRegistryError(f"{call_where}: selection conflicts with a parameter assignment")
                    predicate_parameters = {item.parameter for item in call_bindings}
                    for name, declaration in declarations.items():
                        declaration = _mapping(declaration, call_where)
                        if (
                            declaration.get("required")
                            and declaration.get("default") is None
                            and name not in params and name not in fixed
                            and name not in predicate_parameters
                        ):
                            raise RecipeRegistryError(f"{call_where}: required parameter {name!r} has no assignment/default")
                    outputs = graph.fields_for_endpoint(broker, origin, endpoint)
                    if sql_bindings:
                        # Projection evidence is call-specific. A later mapping
                        # addition cannot invent material absent from SELECT.
                        projected = {column.strip().split(".")[-1] for column in selected.split(",")}
                        outputs = tuple(item for item in outputs if item.raw_field in projected)
                    if None in predicate_parameters:
                        projection = spec.get("projection") or {}
                        selected = next((item.source for item in assignments
                                         if item.parameter == projection.get("param")), None)
                        if selected is not None:
                            if not isinstance(selected, ConstantValueSource) or not isinstance(selected.value, str):
                                raise RecipeRegistryError(f"{call_where}: intrinsic discovery needs a constant projection")
                            columns = {column.strip() for column in selected.value.split(",")}
                            outputs = tuple(item for item in outputs if item.raw_field in columns)
                        constraint, = call_bindings
                        if not any(item.semantic_path == constraint.semantic_path for item in outputs):
                            raise RecipeRegistryError(f"{call_where}: intrinsic discovery projection must emit its selector")
                    calls.append(RecipeCall(
                        endpoint, required, tuple(assignments), outputs,
                        call_bindings,
                        latest_selection,
                        sql_join,
                        delivery.get(endpoint, ()),
                    ))
                if not any(call.required for call in calls):
                    raise RecipeRegistryError(f"{where}: recipe must contain a required call")
                temporal = (_time_selection(recipe["time_selection"], calls, endpoint_defs, graph, where,
                                            target_kind=target_kind) if "time_selection" in recipe else None)
                if temporal is None and any(
                    any(isinstance(source, StepValueSource) and source.path == ("time_context",)
                        for source in (tuple(value for _, value in item.source.inputs)
                                       if isinstance(item.source, EncoderValueSource) else (item.source,)))
                    and (
                        "time_context" in endpoint_defs[call.endpoint]["params"][item.parameter]["binding"]
                        or endpoint_defs[call.endpoint]["params"][item.parameter]["binding"].get("adapter")
                        in {"alertissimo.data_layer.transforms.request:object_mjd_range",
                            "alertissimo.data_layer.transforms.sql:time_window_condition"}
                        or endpoint_defs[call.endpoint]["params"][item.parameter]["binding"].get("adapter_options", {}).get("mode", "detection") != "detection"
                    )
                    for call in calls for item in call.params
                ):
                    raise RecipeRegistryError(f"{where}: candidate-time encoders require time_selection evidence")
                latest = _material_latest(recipe["latest_selection"], calls, endpoint_defs, graph, where, selections) if "latest_selection" in recipe else None
                compiled.append(RecipeCapability(
                    broker, origin, op, alternative_index, tuple(calls), target_kind, temporal,
                    latest,
                ))
        return ProviderCapabilities(tuple(compiled), predicates, selections)
    except (OSError, yaml.YAMLError, RecipeRegistryError) as exc:
        raise RecipeRegistryError(f"{path}: {exc}") from exc


def load_provider_recipes(
    path: Path, graph: CapabilityGraph, endpoint_defs: Mapping[str, Any],
    *, broker: str, origin: str,
    transport_defaults: Mapping[str, Any] | None = None,
) -> tuple[RecipeCapability, ...]:
    """Compatibility inspection API; graph construction loads both declarations."""
    return load_provider_capabilities(
        path, graph, endpoint_defs, broker=broker, origin=origin,
        transport_defaults=transport_defaults,
    ).recipes


__all__ = [
    "CallValueSource", "ConstantValueSource", "EncoderValueSource", "RecipeCall", "SqlJoinCapability",
    "RecipeCapability", "RecipeParameter", "RecipeRegistryError", "StepValueSource",
    "LatestSelectionCapability", "TimeSelectionCapability", "ProviderCapabilities", "load_provider_capabilities", "load_provider_recipes",
]
