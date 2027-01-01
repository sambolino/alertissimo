"""Public value objects used by endpoint execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Mapping

from alertissimo.data_layer.representations import InternalExecutionId, InternalExecutionProvenance


# Known fixed endpoint caveats. These prefixes carry no result/admission logic;
# only this allowlist is eligible to survive the continuation warning gate.
OUTPUT_WARNING_PREFIXES = ("provider_truncation_possible:", "provider_selection_scope:")


def validate_output_warnings(value, *, source="output.warnings") -> tuple[str, ...]:
    """Read fixed, single-line plain-text caveats; never evaluate their content."""
    if not isinstance(value, list) or any(
        not isinstance(message, str) or not message.strip()
        or "\n" in message or "\r" in message
        or not message.startswith(OUTPUT_WARNING_PREFIXES)
        or not message.partition(":")[2].strip()
        for message in value
    ):
        raise ValueError(
            f"{source}: expected a list of non-empty single-line strings with known "
            f"prefixes {OUTPUT_WARNING_PREFIXES!r}"
        )
    return tuple(dict.fromkeys(value))


@dataclass(frozen=True)
class EndpointSpec:
    broker: str
    origin: str
    endpoint: str
    transport_kind: str
    params: Mapping[str, Any] = field(default_factory=dict)
    fixed_params: Mapping[str, Any] = field(default_factory=dict)
    method: str | None = None
    url: str | None = None
    module: str | None = None
    client: str | None = None
    client_method: str | None = None
    headers: Mapping[str, Any] = field(default_factory=dict)
    request_encoding: str = "json"
    required_matrices: tuple[str, ...] = ()
    output_warnings: tuple[str, ...] = ()
    citations: tuple[str, ...] = ()
    output_type: str | None = None
    cone_response_position: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.output_warnings, (list, tuple)):
            raise ValueError("output.warnings must be a list of fixed strings")
        object.__setattr__(self, "output_warnings", validate_output_warnings(list(self.output_warnings)))
        if (not isinstance(self.required_matrices, (list, tuple))
            or any(not isinstance(name, str) or not name for name in self.required_matrices)
            or len(set(self.required_matrices)) != len(self.required_matrices)):
            raise ValueError("required_matrices must be distinct nonempty JSON field names")
        object.__setattr__(self, "required_matrices", tuple(self.required_matrices))
        if self.request_encoding not in {"json", "form"}:
            raise ValueError(
                f"unsupported REST request encoding: {self.request_encoding}"
            )
        for name in ("params", "fixed_params", "headers"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))


@dataclass(frozen=True)
class SkyMapComputation:
    """One kind of completed local calculation on a versioned map."""

    operation: Literal["credible_area", "credible_level", "cone_cover"]
    map_name: str | None
    map_checksum: str | None


@dataclass(frozen=True)
class TransportResult:
    payload: Any
    method: str | None = None
    url: str | None = None
    status_code: int | None = None
    content_type: str | None = None
    sanitized_headers: Mapping[str, str] | None = None
    raw_size_bytes: int | None = None
    receipt_params: Mapping[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionResult:
    payload: Any
    execution_provenance: InternalExecutionProvenance
    warnings: tuple[str, ...] = ()

    @property
    def internal_execution_id(self) -> InternalExecutionId:
        return self.execution_provenance.internal_execution_id
