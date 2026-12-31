"""Registry-driven endpoint executor."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from math import atan2, cos, isfinite, radians, sin, sqrt
import os
import re
from time import perf_counter
from typing import Any, Callable, Mapping

from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance

from .ids import new_internal_execution_id
from .models import EndpointSpec, ExecutionResult, TransportResult
from .policy import EndpointPaginationError, ExecutionPolicy, ExecutionPolicyLimitError, load_execution_policy
from .registry import EndpointRegistry
from .transports import PythonClientTransport, RestTransport, http_error_detail


class MissingEndpointCredentialError(RuntimeError):
    """A required physical endpoint credential could not be resolved."""


class ProviderLimitMismatchError(EndpointPaginationError):
    """The provider rejected the declared physical page-size contract."""


class RegistryEndpointExecutor:
    @staticmethod
    def _check_required_matrices(spec: EndpointSpec, result: TransportResult) -> None:
        """Guard opt-in JSON image products without modifying their pixels."""
        if not spec.required_matrices:
            return
        context = f"{spec.broker}/{spec.origin}/{spec.endpoint}"
        if not isinstance(result.payload, Mapping):
            raise ValueError(f"{context}: required matrices need a JSON object response")
        for name in spec.required_matrices:
            matrix = result.payload.get(name)
            if (not isinstance(matrix, (list, tuple)) or not matrix
                or not isinstance(matrix[0], (list, tuple)) or not matrix[0]
                or any(not isinstance(row, (list, tuple)) or len(row) != len(matrix[0]) for row in matrix)
                or any(value is not None and type(value) not in (int, float) for row in matrix for value in row)):
                raise ValueError(f"{context}: missing or malformed required matrix {name!r}")

    def __init__(
        self,
        registry: EndpointRegistry | None = None,
        transports: Mapping[str, Any] | None = None,
        execution_id_factory: Callable[[], InternalExecutionId] = new_internal_execution_id,
        policy: ExecutionPolicy | None = None,
    ) -> None:
        self.registry = registry or EndpointRegistry()
        self.policy = policy or load_execution_policy()
        self.transports = {
            "rest": RestTransport(),
            "python_client": PythonClientTransport(self.policy),
            **dict(transports or {}),
        }
        self.execution_id_factory = execution_id_factory

    @staticmethod
    def _validated_params(
        spec: EndpointSpec, supplied: Mapping[str, Any]
    ) -> dict[str, Any]:
        unknown = set(supplied) - set(spec.params)
        if unknown:
            raise ValueError(f"unknown endpoint parameters: {', '.join(sorted(unknown))}")
        validated = dict(supplied)
        for name, contract in spec.params.items():
            contract = contract or {}
            if name not in validated and "default" in contract:
                validated[name] = contract["default"]
            if contract.get("required") is True and name not in validated and name not in spec.fixed_params:
                raise ValueError(f"missing required endpoint parameter: {name}")
        # Fixed values are executor-owned and are deliberately applied last.
        validated.update(spec.fixed_params)
        return validated

    @staticmethod
    def _resolved_headers(
        spec: EndpointSpec, supplied: Mapping[str, str] | None
    ) -> dict[str, str] | None:
        """Resolve physical header contracts, with caller values taking priority."""
        resolved = dict(supplied or {})
        for name, contract in spec.headers.items():
            contract = contract or {}
            if name in resolved:
                continue
            environment_variable = contract.get("environment_variable")
            if environment_variable:
                value = os.environ.get(environment_variable)
                if value:
                    # Only raw environment values are supported. Formatting remains
                    # declarative in the endpoint contract.
                    if contract.get("environment_value") != "raw":
                        raise ValueError(
                            f"unsupported environment value format for endpoint header: {name}"
                        )
                    resolved[name] = f"{contract.get('prefix', '')}{value}"
                    continue
            if contract.get("required") is True:
                raise MissingEndpointCredentialError(
                    f"missing required credential for {spec.broker}/{spec.origin}/"
                    f"{spec.endpoint} header {name}; set {environment_variable or 'the header explicitly'}"
                )
        return resolved or None

    @staticmethod
    def _page_parameters(spec: EndpointSpec) -> tuple[str, str | None] | None:
        """Return the declared conventional page and page-size parameters, if any.

        Endpoint contracts already mark transport-owned pagination parameters with
        ``role: pagination``.  The executor supports the common page/page_size form
        without promoting those physical controls into semantic WorkflowIR.
        """

        pagination = {
            name
            for name, raw_contract in spec.params.items()
            if (raw_contract or {}).get("role") == "pagination"
        }
        if "page" not in pagination:
            return None
        return "page", "page_size" if "page_size" in pagination else None

    @staticmethod
    def _offset_parameters(spec: EndpointSpec) -> tuple[str, str] | None:
        pagination = {
            name for name, contract in spec.params.items()
            if (contract or {}).get("role") == "pagination"
        }
        if not pagination.intersection({"offset", "limit"}):
            return None
        if not {"offset", "limit"} <= pagination or "page" in pagination:
            raise EndpointPaginationError(
                "offset pagination requires a declared limit/offset pair without page pagination"
            )
        return "offset", "limit"

    @staticmethod
    def _offset_controls(
        spec: EndpointSpec, params: Mapping[str, Any], *, explicit_offset: bool,
    ) -> tuple[int, int] | None:
        names = RegistryEndpointExecutor._offset_parameters(spec)
        if names is None or explicit_offset:
            return None
        offset_name, limit_name = names
        offset, limit = params.get(offset_name, 0), params.get(limit_name)
        if type(offset) is not int or offset < 0 or type(limit) is not int or limit <= 0:
            raise EndpointPaginationError("offset must be a non-negative integer and limit a positive integer")
        # Some APIs silently clamp a requested page according to account class.
        # A shorter page could then look exhausted. The declaration records a
        # universally safe auto-paging size, not a false absolute API maximum.
        ceiling = (spec.params[limit_name] or {}).get("auto_page_size_max")
        if ceiling is not None:
            if type(ceiling) is not int or ceiling <= 0:
                raise EndpointPaginationError("auto_page_size_max must be a positive integer")
            if limit > ceiling:
                raise EndpointPaginationError(
                    f"automatic offset pagination requires {limit_name} <= "
                    f"auto_page_size_max={ceiling}; the provider may clamp larger pages. "
                    "Use a safe page size, or select an explicit offset for one bounded response."
                )
        return offset, limit

    @staticmethod
    def automatic_page_size(spec: EndpointSpec, name: str, default: int) -> int:
        contract = spec.params[name]
        size = contract.get("auto_page_size", default)
        ceiling = contract.get("auto_page_size_max", size)
        if type(size) is not int or size <= 0 or type(ceiling) is not int or ceiling <= 0:
            raise EndpointPaginationError("automatic page size and ceiling must be positive integers")
        return min(size, ceiling)

    def _auto_paginated_params(
        self,
        spec: EndpointSpec,
        params: Mapping[str, Any],
        *,
        caller_supplied_page: bool,
    ) -> dict[str, Any]:
        """Choose an efficient physical page size for transparent auto-pagination.

        Provider defaults are intentionally left truthful in endpoint declarations.
        When Alertissimo owns pagination, however, using a provider's interactive
        default of only a handful of rows can require many serial calls. The
        page-size contract may declare ``auto_page_size``; otherwise the declarative
        execution policy supplies the global fallback. A caller selecting an explicit
        page keeps the provider's normal one-page semantics and is not rewritten here.
        """

        prepared = dict(params)
        page_parameters = self._page_parameters(spec)
        if caller_supplied_page or page_parameters is None:
            return prepared
        _, page_size_param = page_parameters
        if page_size_param is None:
            return prepared
        if page_size_param in prepared:
            size = prepared[page_size_param]
            ceiling = spec.params[page_size_param].get("auto_page_size_max")
            if type(size) is not int or size <= 0:
                raise EndpointPaginationError(f"{page_size_param} must be a positive integer")
            if ceiling is not None and (type(ceiling) is not int or ceiling <= 0):
                raise EndpointPaginationError("auto_page_size_max must be a positive integer")
            if ceiling is not None and size > ceiling:
                raise EndpointPaginationError(
                    f"automatic pagination requires {page_size_param} <= "
                    f"auto_page_size_max={ceiling}. Use a safe page size or select an explicit page."
                )
        else:
            prepared[page_size_param] = self.automatic_page_size(
                spec, page_size_param, self.policy.default_auto_page_size,
            )
        return prepared

    @staticmethod
    def _check_cone_page(spec: EndpointSpec, params: Mapping[str, Any], payload: Any) -> None:
        if spec.cone_response_position is None or not {"ra", "dec", "radius"} <= params.keys():
            return
        ra_field, dec_field = spec.cone_response_position
        route = f"{spec.broker}/{spec.origin}/{spec.endpoint}"
        rows = payload.get("items") if isinstance(payload, Mapping) else payload
        if isinstance(rows, str):
            from csv import DictReader
            from io import StringIO

            rows = DictReader(StringIO(rows))
        elif hasattr(rows, "columns") and hasattr(rows, "to_dict"):
            rows = rows.to_dict("records")
        if rows is None:
            raise EndpointPaginationError(f"{route}: cone response did not contain object rows")

        ra, dec, radius = params["ra"], params["dec"], params["radius"]
        # Haversine remains accurate at the sub-arcsecond scale.
        for row in rows:
            try:
                row_ra, row_dec = float(row[ra_field]), float(row[dec_field])
            except (KeyError, TypeError, ValueError):
                continue  # An unknown position cannot establish an out-of-cone row.
            if not isfinite(row_ra) or not isfinite(row_dec) or not -90 <= row_dec <= 90:
                continue
            half_chord = min(1.0, sin(radians(row_dec - dec) / 2)**2
                             + cos(radians(dec)) * cos(radians(row_dec)) * sin(radians(row_ra - ra) / 2)**2)
            separation = 2 * atan2(sqrt(half_chord), sqrt(1 - half_chord)) * 206264.80624709636
            if separation > radius + 1e-6:
                raise EndpointPaginationError(
                    f"{route}: cone response contains an object outside the requested radius "
                    f"({separation:.6g} arcsec from the centre, radius {radius:g} arcsec)"
                )

    @staticmethod
    def _call_transport(
        transport: Any,
        spec: EndpointSpec,
        params: Mapping[str, Any],
        headers: Mapping[str, str] | None,
    ) -> TransportResult:
        try:
            result = (
                transport.execute(spec, params, headers)
                if headers is not None
                else transport.execute(spec, params)
            )
        except Exception as error:
            limits = {
                name: ceiling for name, contract in spec.params.items()
                if name in params and (ceiling := (contract or {}).get("auto_page_size_max")) is not None
            }
            lasair_query = spec.broker == "lasair" and spec.endpoint == "query"
            if not limits and not lasair_query:
                raise
            status, detail = http_error_detail(error)
            if lasair_query and status == 400:
                try:
                    payload = json.loads(detail)
                except json.JSONDecodeError:
                    payload = None
                if isinstance(payload, dict) and isinstance(payload.get("error"), str):
                    # Lasair can echo the SQL, including LIMIT, in its query error.
                    raise ValueError(f"Lasair rejected the query (HTTP 400): {payload['error']}") from error
            if status is not None and 400 <= status < 500 and status != 429:
                for name, ceiling in limits.items():
                    if re.search(rf"\b{re.escape(name)}\b", detail):
                        route = f"{spec.broker}/{spec.origin}/{spec.endpoint}"
                        raise ProviderLimitMismatchError(
                            f"provider_limit_mismatch: {route} returned HTTP {status} for "
                            f"{name}={params[name]} (declared maximum {ceiling})."
                        ) from error
            raise
        if not isinstance(result, TransportResult):
            raise TypeError("endpoint transports must return TransportResult")
        RegistryEndpointExecutor._check_cone_page(spec, params, result.payload)
        return result

    @staticmethod
    def _merge_transport_results(
        first: TransportResult,
        last: TransportResult,
        *,
        payload: Any,
        raw_size_bytes: int | None,
    ) -> TransportResult:
        """Represent one logical endpoint execution whose transport used pages."""

        return TransportResult(
            payload=payload,
            method=first.method or last.method,
            url=first.url or last.url,
            status_code=last.status_code if last.status_code is not None else first.status_code,
            content_type=first.content_type or last.content_type,
            sanitized_headers=first.sanitized_headers or last.sanitized_headers,
            raw_size_bytes=raw_size_bytes,
        )

    @staticmethod
    def _summed_raw_size(results: list[TransportResult]) -> int | None:
        sizes = [result.raw_size_bytes for result in results]
        return sum(size for size in sizes if size is not None) if any(
            size is not None for size in sizes
        ) else None

    def _policy_limit_error(self, spec: EndpointSpec) -> ExecutionPolicyLimitError:
        return ExecutionPolicyLimitError(
            "automatic pagination reached configured execution-policy limit "
            f"max_auto_pages={self.policy.max_auto_pages} for "
            f"{spec.broker}/{spec.origin}/{spec.endpoint}; policy source: "
            f"{self.policy.source_path}. Please narrow your search or deliberately change "
            "the physical execution policy; results are not silently truncated."
        )

    @staticmethod
    def _json_result_limit(
        spec: EndpointSpec, params: Mapping[str, Any],
    ) -> tuple[str, int] | None:
        """Read an opt-in ceiling for a non-paginated JSON array response.

        This detects saturation only. Fewer returned rows do not by themselves
        prove population completeness: provider-side grouping and post-filters
        still need separate admission evidence. Explicit raw export modes retain
        their physical one-response behavior and have no row-count guarantee.
        """
        names = [
            name for name, contract in spec.params.items()
            if (contract or {}).get("role") == "result_limit"
        ]
        if not names:
            return None
        if (
            len(names) != 1 or RegistryEndpointExecutor._page_parameters(spec)
            or RegistryEndpointExecutor._offset_parameters(spec)
        ):
            raise EndpointPaginationError(
                "result_limit requires one ceiling on a non-paginated JSON array"
            )
        name, = names
        value = params.get(name)
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            value = int(value)
        if type(value) is not int or value <= 0:
            raise EndpointPaginationError(f"result_limit parameter {name!r} must be a positive integer")
        if any(
            (contract or {}).get("role") == "output_format"
            and params.get(parameter) != "json"
            for parameter, contract in spec.params.items()
        ):
            return None
        return name, value

    @staticmethod
    def _check_result_limit(
        spec: EndpointSpec, result: TransportResult, limit: tuple[str, int] | None,
    ) -> None:
        if limit is None:
            return
        context = f"{spec.broker}/{spec.origin}/{spec.endpoint}"
        if not isinstance(result.payload, list):
            raise EndpointPaginationError(
                f"cannot verify result_limit for {context}: expected a JSON array"
            )
        name, ceiling = limit
        if len(result.payload) >= ceiling:
            raise EndpointPaginationError(
                f"incomplete result from {context}: returned {len(result.payload)} rows "
                f"at the physical ceiling {name}={ceiling}; completeness cannot be "
                "established. Please narrow your search by shortening the time window "
                "or tightening the query. No successful "
                "partial result is returned."
            )

    def _execute_with_pagination(
        self,
        transport: Any,
        spec: EndpointSpec,
        params: Mapping[str, Any],
        headers: Mapping[str, str] | None,
        *,
        caller_supplied_page: bool,
    ) -> TransportResult:
        """Execute and exhaust a declared page-based result when the caller did not select one page.

        Providers expose two shapes used by current registry endpoints: a wrapper
        containing ``items`` plus ``next``/``has_next`` metadata, and a bare list
        where a client library has stripped that wrapper.  Both remain transport
        details.  Normalization receives one shape-compatible aggregate payload.
        """

        first = self._call_transport(transport, spec, params, headers)
        page_parameters = self._page_parameters(spec)
        if caller_supplied_page or page_parameters is None:
            return first

        page_param, page_size_param = page_parameters
        payload = first.payload
        results = [first]

        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            merged_items = list(payload["items"])
            current_payload = payload
            current_page = current_payload.get("page", 1)
            seen_pages = {current_page}

            while bool(current_payload.get("has_next")) or current_payload.get("next") is not None:
                if len(results) >= self.policy.max_auto_pages:
                    raise self._policy_limit_error(spec)
                next_page = current_payload.get("next")
                if next_page is None:
                    try:
                        next_page = int(current_page) + 1
                    except (TypeError, ValueError) as exc:
                        raise EndpointPaginationError(
                            "paginated response has has_next=true but no usable next page"
                        ) from exc
                if next_page in seen_pages:
                    raise EndpointPaginationError(
                        f"paginated response repeated page {next_page!r} for "
                        f"{spec.broker}/{spec.origin}/{spec.endpoint}"
                    )
                seen_pages.add(next_page)
                page_params = dict(params)
                page_params[page_param] = next_page
                page_result = self._call_transport(transport, spec, page_params, headers)
                if not isinstance(page_result.payload, dict) or not isinstance(
                    page_result.payload.get("items"), list
                ):
                    raise EndpointPaginationError(
                        "paginated endpoint changed payload shape between pages"
                    )
                results.append(page_result)
                current_payload = page_result.payload
                current_page = current_payload.get("page", next_page)
                merged_items.extend(current_payload["items"])

            merged = dict(payload)
            merged["items"] = merged_items
            if "next" in merged:
                merged["next"] = None
            if "has_next" in merged:
                merged["has_next"] = False
            return self._merge_transport_results(
                first,
                results[-1],
                payload=merged,
                raw_size_bytes=self._summed_raw_size(results),
            )

        if isinstance(payload, list):
            merged_items = list(payload)
            if not payload:
                return first

            declared_page_size = params.get(page_size_param) if page_size_param else None
            try:
                effective_page_size = (
                    int(declared_page_size)
                    if declared_page_size is not None
                    else len(payload)
                )
            except (TypeError, ValueError) as exc:
                raise EndpointPaginationError("page_size must be an integer") from exc
            if effective_page_size <= 0:
                raise EndpointPaginationError("page_size must be positive")
            if len(payload) < effective_page_size:
                return first

            page_number = 1
            previous_payload = payload
            while len(previous_payload) >= effective_page_size:
                if len(results) >= self.policy.max_auto_pages:
                    raise self._policy_limit_error(spec)
                page_number += 1
                page_params = dict(params)
                page_params[page_param] = page_number
                page_result = self._call_transport(transport, spec, page_params, headers)
                if not isinstance(page_result.payload, list):
                    raise EndpointPaginationError(
                        "paginated endpoint changed payload shape between pages"
                    )
                if page_result.payload and page_result.payload == previous_payload:
                    raise EndpointPaginationError(
                        f"paginated endpoint repeated page content at page {page_number}"
                    )
                results.append(page_result)
                previous_payload = page_result.payload
                merged_items.extend(previous_payload)
                if not previous_payload:
                    break

            return self._merge_transport_results(
                first,
                results[-1],
                payload=merged_items,
                raw_size_bytes=self._summed_raw_size(results),
            )

        return first

    def _execute_with_offsets(
        self, transport: Any, spec: EndpointSpec, params: Mapping[str, Any],
        headers: Mapping[str, str] | None, controls: tuple[int, int],
    ) -> TransportResult:
        """Exhaust a declared JSON-array offset query as one logical execution.

        Stable ordering and a consistent provider population remain caller/query
        obligations. Offset mechanics alone do not provide snapshot isolation.
        """
        offset, limit = controls
        results: list[TransportResult] = []
        merged: list[Any] = []
        while True:
            if len(results) >= self.policy.max_auto_pages:
                raise self._policy_limit_error(spec)
            page_params = {**params, "offset": offset}
            result = self._call_transport(transport, spec, page_params, headers)
            payload = result.payload
            if not isinstance(payload, list):
                raise EndpointPaginationError(
                    f"offset pagination expected a JSON array for "
                    f"{spec.broker}/{spec.origin}/{spec.endpoint} at offset {offset}"
                )
            if len(payload) > limit:
                raise EndpointPaginationError("offset response exceeded the requested limit")
            if payload and any(payload == prior.payload for prior in results):
                raise EndpointPaginationError(f"offset pagination repeated page content at offset {offset}")
            results.append(result)
            merged.extend(payload)
            if len(payload) < limit:
                return self._merge_transport_results(
                    results[0], result, payload=merged,
                    raw_size_bytes=self._summed_raw_size(results),
                )
            offset += limit

    def execute(
        self,
        broker: str,
        origin: str,
        endpoint: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> ExecutionResult:
        spec = self.registry.resolve(broker, origin, endpoint)
        supplied = dict(params or {})
        validated = self._validated_params(spec, supplied)
        if spec.cone_response_position is not None and {"ra", "dec", "radius"} <= validated.keys():
            for coordinate in ("ra", "dec"):
                if validated[coordinate] == 0:
                    validated[coordinate] = 1e-6
        caller_supplied_page = "page" in supplied
        validated = self._auto_paginated_params(
            spec,
            validated,
            caller_supplied_page=caller_supplied_page,
        )
        explicit_offset = "offset" in supplied or "offset" in spec.fixed_params
        offset_controls = self._offset_controls(spec, validated, explicit_offset=explicit_offset)
        result_limit = self._json_result_limit(spec, validated)
        resolved_headers = self._resolved_headers(spec, headers)
        execution_id = self.execution_id_factory()
        started = datetime.now(timezone.utc)
        timer = perf_counter()
        transport = self.transports[spec.transport_kind]
        if offset_controls is not None:
            transport_result = self._execute_with_offsets(
                transport, spec, validated, resolved_headers, offset_controls,
            )
        else:
            transport_result = self._execute_with_pagination(
                transport,
                spec,
                validated,
                resolved_headers,
                caller_supplied_page=caller_supplied_page,
            )
        self._check_result_limit(spec, transport_result, result_limit)
        self._check_required_matrices(spec, transport_result)
        elapsed_ms = (perf_counter() - timer) * 1000
        finished = datetime.now(timezone.utc)
        provenance = InternalExecutionProvenance(
            internal_execution_id=execution_id,
            broker=spec.broker,
            origin=spec.origin,
            endpoint=spec.endpoint,
            params={**validated, **transport_result.receipt_params},
            status="success",
            started_at=started.isoformat(),
            finished_at=finished.isoformat(),
            elapsed_ms=elapsed_ms,
            transport=getattr(transport, "name", spec.transport_kind),
            method=transport_result.method or spec.method,
            url=transport_result.url or spec.url,
            sanitized_headers=(
                {
                    **dict(transport_result.sanitized_headers or {}),
                    **{
                        name: "<redacted>"
                        for name in spec.headers
                        if resolved_headers is not None and name in resolved_headers
                    },
                }
                if transport_result.sanitized_headers is not None
                or resolved_headers is not None
                else None
            ),
            response_status_code=transport_result.status_code,
            response_content_type=transport_result.content_type,
            raw_size_bytes=transport_result.raw_size_bytes,
        )
        return ExecutionResult(payload=transport_result.payload, execution_provenance=provenance,
                               warnings=transport_result.warnings)


EndpointExecutor = RegistryEndpointExecutor
